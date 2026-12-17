// ?mock=1: a fictional case that answers every call in api.js, so the flow clicks through with no backend.
// Everyone here is made up. Pictures are drawn, not fetched.
const wait = (ms = 250) => new Promise(r => setTimeout(r, ms));
const pic = (hue, label = '') => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${hue},55%,62%)"/><stop offset="1" stop-color="hsl(${hue + 40},50%,32%)"/></linearGradient></defs><rect width="320" height="200" fill="url(#g)"/><circle cx="250" cy="60" r="26" fill="rgba(255,255,255,.35)"/><path d="M0 200 L90 110 L150 160 L210 95 L320 200Z" fill="rgba(0,0,0,.22)"/><text x="18" y="182" font-family="sans-serif" font-size="18" fill="rgba(255,255,255,.85)">${label}</text></svg>`);
const tall = (hue, label = '') => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 320"><rect width="180" height="320" fill="hsl(${hue},45%,42%)"/><circle cx="130" cy="70" r="22" fill="rgba(255,255,255,.35)"/><path d="M0 320 L60 200 L100 250 L140 180 L180 320Z" fill="rgba(0,0,0,.22)"/><text x="12" y="304" font-family="sans-serif" font-size="16" fill="rgba(255,255,255,.85)">${label}</text></svg>`); // a 9:16 frame, as TikTok posts are
const face = hue => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="hsl(${hue},40%,82%)"/><circle cx="50" cy="40" r="18" fill="hsl(${hue},30%,55%)"/><path d="M18 100c4-22 18-32 32-32s28 10 32 32z" fill="hsl(${hue},30%,55%)"/></svg>`);

const NOTICE_WARMING = 'Hunt is starting up: the first review in a while takes about 30 seconds longer.'; // hunt/scan.py sends the same line
const SLUG = 'dana-mercer-demo';
const CASES = [
  { slug: SLUG, label: 'Dana Mercer', headline: '3 accounts chosen · 24 moments to look at', created: '2026-11-28T15:00:00Z', kind: 'insurance' },
  { slug: 'rob-tillman-demo', label: 'Rob Tillman', headline: 'Not searched yet', created: '2026-11-20T15:00:00Z', kind: 'insurance' },
];
const cand = (url, handle, name, hue, score, why, clues = [], confirmed = null) => ({ url, handle, name, photo: face(hue), score, why, clues, confirmed });
let platforms = [
  { key: 'instagram', name: 'Instagram', status: 'found', candidates: [cand('https://instagram.example/danamercer', 'danamercer', 'Dana Mercer', 340, 0.92, 'Same face as the reference photo, and the bio names her town and her husband Luis.', [{ type: 'photo', quote: 'Face matches the reference photo', url: 'https://instagram.example/danamercer' }, { type: 'person', quote: 'Tagged with Luis Mercer, listed as her spouse', url: 'https://instagram.example/p/1' }])] },
  { key: 'facebook', name: 'Facebook', status: 'several', candidates: [
    cand('https://facebook.example/dana.mercer.71', 'dana.mercer.71', 'Dana Mercer', 20, 0.78, 'Lives in Brandon, FL and is friends with Luis Mercer.', [{ type: 'place', quote: 'Lives in Brandon, Florida', url: 'https://facebook.example/dana.mercer.71/about' }]),
    cand('https://facebook.example/danamercer.art', 'danamercer.art', 'Dana Mercer Art', 200, 0.31, 'Same name, but a studio in Oregon with no link to the claim.')] },
  { key: 'x', name: 'X', status: 'none', why_not: 'No account under her name, email or handles.', candidates: [], hidden: 3, namesakes: [{ url: 'https://x.example/dana_mercer_oh', site: 'X', name: 'Dana Mercer', why: 'Only the name searched for is shared; nothing else on the page agrees.' }, { url: 'https://x.example/danamercer88', site: 'X', name: 'Dana M.', why: 'The page lists Columbus, Ohio; nothing else on the page agrees.' }, { url: 'https://x.example/dmercer_photo', site: 'X', name: 'D. Mercer Photo', why: 'Only the handle searched for is shared; nothing else on the page agrees.' }] },
  { key: 'tiktok', name: 'TikTok', status: 'found', candidates: [cand('https://tiktok.example/@dmercer_fl', 'dmercer_fl', 'D Mercer', 160, 0.55, 'Uses the same handle as her Instagram with "_fl" added; videos filmed at the same lake.')] },
  { key: 'threads', name: 'Threads', status: 'private', why_not: 'No visible content is available, which may be due to privacy settings.', candidates: [] },
  { key: 'linkedin', name: 'LinkedIn', status: 'not_checked', why_not: 'Not checked yet.', candidates: [] },
  { key: 'snapchat', name: 'Snapchat', status: 'blocked', why_not: 'Snapchat refused Hunt’s reads (browser: sign-in wall); try again later or open it yourself', candidates: [] }, // rank: refused every read, so not looked at, never "nothing there"
  { key: 'youtube', name: 'YouTube', status: 'not_checked', candidates: [] },
  { key: 'strava', name: 'Strava', status: 'found', candidates: [cand('https://strava.example/athletes/551', 'Dana M.', 'Dana M.', 120, 0.66, 'Rides out of Brandon, FL; profile photo shows the same dog as her Instagram.')] },
];
// The new kinds of ties (search's ties with footage's same_posts and face.others, collect's birthday and LinkedIn), each
// with `pics` where there is something to see side by side: [{src, site, date, url}]
platforms[0].candidates[0].ties = [
  { kind: 'post', for: true, strong: true, text: 'The same photo was posted on both accounts (Instagram, March 3, 2025; TikTok, March 4, 2025)', short: 'The same photo on both accounts',
    url: 'https://instagram.example/p/garden', pics: [{ src: pic(110, 'Garden bed'), site: 'Instagram', date: '2025-03-03', url: 'https://instagram.example/p/garden' }, { src: tall(112, 'Garden bed'), site: 'TikTok', date: '2025-03-04', url: 'https://tiktok.example/@dmercer_fl/video/9' }] },
  { kind: 'face', for: true, strong: true, text: '1 of 5 posts on this account shows the same face as the face in 25 posts on the chosen TikTok', short: 'The same face as on the chosen TikTok',
    url: 'https://instagram.example/p/lake', pics: [{ src: face(340), site: 'Instagram', date: '2025-06-14', url: 'https://instagram.example/p/lake' }, { src: face(342), site: 'TikTok', date: '2025-05-30', url: 'https://tiktok.example/@dmercer_fl/video/4' }] },
  { kind: 'birthday', for: true, strong: false, text: 'The profile shows March 14 as the birthday, the same day as the date of birth you typed', short: 'Birthday March 14, as typed' },
  { kind: 'employer', for: true, strong: false, text: 'LinkedIn lists Tampa Bay Tile as the employer, the employer you typed', short: 'Works at Tampa Bay Tile, as typed' }];
Object.assign(platforms.find(p => p.key === 'facebook').candidates[0], { friends_list: 'listed', ties: [
  { kind: 'circle', for: true, strong: true, text: 'Its friends or followers include Luis Mercer (spouse), from People they know', url: 'https://facebook.example/dana.mercer.71/friends', label: 'Spouse in friends', word: 'Spouse', line: 'Luis Mercer is in their friends list' },
  { kind: 'birthday', for: true, strong: true, text: 'The profile gives a birthday of June 14, the same month and day as the file’s date of birth', url: 'https://facebook.example/dana.mercer.71/about', label: 'Birthday matches', line: 'The About page says June 14' },
  { kind: 'photo', for: true, strong: true, text: 'Same profile photo as the possible Instagram account', to: 'https://instagram.example/danamercer', label: 'Same photo as Instagram', line: 'The profile photo on both accounts',
    pics: [{ src: face(340), site: 'Facebook', date: '2025-02-10', url: 'https://facebook.example/dana.mercer.71' }, { src: face(340), site: 'Instagram', date: '2025-02-08', url: 'https://instagram.example/danamercer' }] },
  { kind: 'circle', for: true, strong: false, text: 'Dana Mercer commented on 3 of Luis Mercer’s (spouse) Facebook posts; one, posted 2025-01-01, reads “Proud of you”', label: 'Comments on spouse’s posts', where: 'comment', line: 'Commented “Proud of you” on January 1, 2025', url: 'https://facebook.example/luis.mercer/posts/88?comment=3' }] });
Object.assign(platforms.find(p => p.key === 'facebook').candidates[1], { friends_list: 'private' });
platforms.find(p => p.key === 'facebook').candidates.push({ ...cand('https://facebook.example/dana.mercer.fl', 'dana.mercer.fl', 'Dana M', 300, 0.52, 'Lists Brandon, FL as home'), friends_list: 'not read' }); // a second possible one on the same site: they stack on the hunting wall
platforms.find(p => p.key === 'tiktok').candidates[0].ties = [{ kind: 'city', for: false, strong: true, text: 'The profile lists Denver, Colorado; the report has no address in Colorado', short: 'Lists Denver, Colorado' },
  { kind: 'birthday', for: false, strong: true, text: 'The profile shows a birthday of July 2, not March 14', short: 'Birthday July 2' }];
const CATS = ['Lifting', 'Sport', 'Yard work', 'Travel', 'Driving'];
// One account with many videos of the person talking, plus some physical ones: 140 moments over 30 days
const QUOTES = ['I can’t even pick up my little one since the accident.', 'Day 12 of physical therapy, my back is killing me.', 'The insurance company keeps calling me about the claim.',
  'My lawyer says not to talk about the accident but here we are.', 'I haven’t been able to work since March.', 'Feeling a little better today, still can’t bend over.'];
const REEL = Array.from({ length: 140 }, (_, i) => {
  const talks = i % 5 !== 4, day = Math.floor(i / 5), posted = new Date(Date.UTC(2026, 2, 8 + day * 3, 15 + (i % 5), 0));
  return { id: 100 + i, post_id: 500 + i, thumb: pic(10 + i * 17, ''), t0: 0, t1: 30, platform: 'TikTok', url: `https://tiktok.example/@dmercer_fl/video/${i}`,
    categories: talks ? (i % 7 === 3 ? ['sport', 'talks'] : ['about_case', 'talks']) : i % 10 === 9 ? ['face'] : [['lifting', 'sport', 'activity'][i % 3]],
    who_text: i % 9 === 8 ? 'a different face from the reference' : 'matches the reference face',
    sentence: talks ? 'A woman talks to the camera in a kitchen.' : i % 10 === 9 ? 'A clear, front-on view of the face that appears most often in this account\'s posts' : ['A person carries two bags of mulch from a truck to a garden.', 'A person paddles a kayak across a lake.', 'A person plays pickleball.'][i % 3],
    quote: talks ? QUOTES[i % QUOTES.length] : null, quote_t: talks ? (i % 11 === 0 ? null : 3 + (i * 7) % 50) : null, caption: talks ? ['#recovery #day' + day, 'Update on everything 🙏', 'Long day.'][i % 3] : 'Weekend!',
    days_after: Math.round((posted - Date.UTC(2026, 2, 5)) / 864e5), who: 'him', score: 0.9 - (i % 10) * 0.05, posted_at: posted.toISOString(), child_faces: false, status: i < 2 ? 'kept' : null };
});
// One said in Spanish over several lines, and one only written in the caption
Object.assign(REEL[2], { lang: 'spanish', quote: 'No puedo cargar a mi hija desde el accidente.', quote_t: 8, quote_translation: 'I can’t carry my daughter since the accident.',
  quotes: [{ t: 8, text: 'No puedo cargar a mi hija desde el accidente.', translation: 'I can’t carry my daughter since the accident.' }, { t: 21, text: 'El seguro no me ha pagado nada.', translation: 'The insurance hasn’t paid me anything.' }] });
Object.assign(REEL[6], { categories: ['about_case'], kind: 'caption', quote: 'Two months since the crash and still no word on my claim', quote_t: null, caption: 'Two months since the crash and still no word on my claim' });
const POSTS = Array.from({ length: 18 }, (_, i) => ({
  url: `https://instagram.example/p/${i}`, posted_at: new Date(Date.UTC(2026, 0, 10 + i * 13)).toISOString(), text: ['Lake day!', 'New garden bed done 🌱', 'Sunday ride', 'Family BBQ', 'Back at it'][i % 5],
  platform: ['Instagram', 'TikTok', 'Facebook', 'Strava'][i % 4], thumb: pic(30 + i * 19), by_others: i % 5 === 4, date_confidence: i % 6 === 5 ? 'approx' : 'exact',
}));

const PULLS = [['media-demo', '@dana.mercer', '2026-12-04'], ['media-demo-2', '@rtillman, @rob.t', '2026-12-02'], ['media-demo-3', '@kayla.o', '2026-11-28']]
  .map(([slug, label, created]) => ({ slug, label, created, type: 'media', news: [], photos: 17, videos: 5, accounts: slug === 'media-demo-2' ? 2 : 1, pics: [] }));
export async function cases() { await wait(); return [...CASES.map((c, i) => i ? c : { ...c, watch: { on: true, every_days: 30, next: '2026-12-01' } }), ...PULLS]; }
export async function investigate() { await wait(); return { job: 'mock-job' }; }
export async function removeCase() { await wait(); return {}; }
const DETAILS = { injury_date: '2026-03-05', limits: 'Can’t lift more than 10 lb, kneel or drive far', look_for: ['activity', 'lifting'] };
export async function saveDetails(slug, body) { await wait(200); Object.assign(DETAILS, body); return { ok: true }; }
export async function caseInfo(slug) { await wait(); const c = CASES.find(x => x.slug === slug) || CASES[0]; return { slug, details: { label: c.label, ...DETAILS } }; }
export async function intake() {
  await wait(900);
  return { name: 'Dana Lynn Mercer', dob: '1987-06-14', address: '412 Lakeview Dr', city: 'Brandon', state: 'FL', claim_no: 'WC-2026-01182', client: 'Sample Mutual (fictional)', adjuster: 'J. Ortiz',
    injury_date: '2026-03-05', limits: "Can't lift more than 10 lb, kneel or drive long distances", people: [{ name: 'Luis Mercer', relation: 'spouse' }, { name: 'Tampa Bay Tile', relation: 'employer' }],
    confidence: { name: 0.98, dob: 0.95, address: 0.9, injury_date: 0.62, limits: 0.8 },
    kind: 'tlo', name_parts: { first: 'Dana', middle: 'Lynn', last: 'Mercer' }, physical: { height: '5\'6"', weight: '140 lbs' },
    emails: ['dana.mercer@example.com', 'dlm87@example.net'], phones: ['+18135550143', '+18135550190'], aliases: ['Dana L Mercer', 'Dana Ruiz'],
    addresses: [{ address: '412 Lakeview Dr, Brandon, FL 33511', from: '04/2019', to: '11/2026' }, { address: '9 Palm Ct, Tampa, FL 33602', from: '01/2014', to: '03/2019' }],
    relatives: [{ name: 'Luis Mercer', relation: 'spouse', age: 40, city: 'Brandon' }, { name: 'Maria Ruiz', relation: 'mother', age: 63, city: 'Hialeah' }, { name: 'Kayla Brooks', relation: 'associate', age: 35, city: 'Brandon' }],
    employers: [{ name: 'TAMPA BAY TILE', city: 'Tampa', from: '06/2018', to: '03/2026' }], vehicles: [{ year: 2020, make: 'Toyota', model: 'Tacoma', colour: 'silver', plate_state: 'FL', plate: 'DEMO42' }],
    seeds: ['email:dana.mercer@example.com', 'email:dlm87@example.net', 'phone:+18135550143', 'phone:+18135550190', 'name:Dana L Mercer', 'name:Dana Ruiz', 'address:412 Lakeview Dr, Brandon, FL 33511', 'employer:TAMPA BAY TILE'],
    known_people: 'Luis Mercer (spouse, 40, Brandon FL)\nMaria Ruiz (mother, 63, Hialeah FL)\nKayla Brooks (associate, 35, Brandon FL)' };
}
const FACTS = (() => { const u = 'https://tiktok.example/@danamercer/video/7', say = (q, n = u) => `A video posted March 3, 2026 says: “${q}” (${n}).`, f = (kind, n, text) => ({ id: `${kind}:m${n}`, kind, text, decision: null }); return [
  f('area', 1, say('I moved to Brandon in 2019 for a job and I’ve lived here ever since.')), f('hometown', 2, 'A possible hometown, Dayton, Ohio: ' + say('I grew up in Dayton, like the middle of nowhere.')),
  f('work', 3, say('I work as a project manager at Summit Ridge Builders.', 'https://tiktok.example/@danamercer/video/9')), f('school', 4, say('I studied business at Wright State, graduated in 2012.')),
  f('vehicles', 5, say('I finally bought my first car, a 2021 Subaru Outback, green obviously.', 'https://tiktok.example/@danamercer/video/12'))]; })();
export async function profileLines() { await wait(); const out = { area: [], hometown: [], work: [], school: [], vehicles: [], rejected: [] };
  for (const x of FACTS) x.decision === 'not right' ? out.rejected.push({ id: x.id, kind: x.kind, text: x.text }) : out[x.kind].push({ id: x.id, text: x.decision === 'right' ? x.text.replace('A possible hometown', 'The hometown') : x.text, decision: x.decision }); return out; }
export async function factCall(slug, id, decision) { await wait(200); const x = FACTS.find(f => f.id === id); if (x) x.decision = decision; return { id, decision }; }
export async function known() { await wait(); const r = await intake(); return { ...r, name_parts: { full: r.name, ...r.name_parts }, physical: { sex: 'Female', height: '5\'6"', weight: '140 lbs', eyes: 'Brown' } }; }
const seen = {}; export async function placeViewed(slug, b) { return seen[b.address] = { address: b.address, opened_at: seen[b.address]?.opened_at || new Date().toISOString(), her_words: b.her_words ?? seen[b.address]?.her_words ?? '' }; }
export async function idExtras() { await wait(600); return { locked: null, candidates: [{ identifier: '1548273901', kind: 'NPI number', site: 'NPPES', url: 'https://records.example/npi/1548273901', fullname: 'MERCER, DANA L', location: 'Tampa, FL', agreed: ['name', 'town'] }, { identifier: 'CNA 884102', kind: 'licence number', site: 'Florida Department of Health', url: 'https://records.example/fl/cna/884102', fullname: 'MERCER, DANA', location: 'Brandon, FL', agreed: ['name'] }] }; }
let PID = null; // her answer on the possible ID: 'keep', 'not it' or null
export async function decidePossibleId(slug, decision) { if (!['keep', 'not it'].includes(decision)) throw Object.assign(new Error('bad decision'), { status: 400 }); PID = decision; return possibleId(); }
export async function possibleId() { await wait(500); if (PID === 'not it') return {}; return { decision: PID,  type: 'nursing license', state: 'FL', identifier: 'RN 1234567', name: 'Dana Mercer', city: 'Tampa', issued: '2019-03-03', expires: '2027-07-31', status: 'active', issuer: 'Florida Department of Health', url: 'https://records.example/fl/rn/1234567', checked_at: '2026-12-05T15:00:00Z', screenshot: '', agreed: ['name', 'town', 'birth year'] }; }
const AIR = []; // aerial photographs the mock case keeps
export async function aerials() { await wait(200); return { views: structuredClone(AIR) }; }
export async function aerial(slug, address) { await wait(1500); const views = [['2019-01-14', 150], ['2023-02-02', 95]].map(([date, hue]) => ({ address, date, source: 'Hillsborough County aerial survey', quote: `Aerial photograph dated ${date}`, file: pic(hue, date.slice(0, 4)) }));
  for (const v of views) if (!AIR.some(x => x.address === v.address && x.date === v.date)) AIR.push(v); return { views, kept: views.length }; }
export async function places() { await wait(700); const r = await intake(); return { addresses: r.addresses.map((a, i) => ({ ...a, county: 'Hillsborough', map: '#', street_view: '#', aerial: i ? [] : [{ name: 'Hillsborough County Property Appraiser', url: '#' }], viewed: seen[a.address] || null })) }; }
export async function subjectFile(slug, r) { await wait(); return r; }
export async function addSeeds() { await wait(); return { seeds: [] }; }
const NO = []; // suggestions she declined on this case
export async function suggestNo(slug, value) { await wait(150); if (!value || value.length > 500) throw Object.assign(new Error('bad value'), { status: 400 }); if (!NO.includes(value)) NO.push(value); return { value, no: [...NO] }; }
export async function suggestions() { await wait(); return ([{ value: 'dmercer_tile', kind: 'username', why: 'In the Instagram bio', source_url: 'https://instagram.example/danamercer' }, { value: 'dana@tampabaytile.example', kind: 'email', why: 'On the Facebook page', source_url: 'https://facebook.example/dana.mercer.71' },
  { value: 'https://www.tampabaytile.example/about?utm_source=ig&utm_medium=bio', kind: 'link', why: 'Linked from https://instagram.example/danamercer?utm_source=profile, from an account that shares a rare username, not yet confirmed', source_url: 'https://instagram.example/danamercer' },
  { value: 'dana.m.tile', kind: 'username', why: 'On a TikTok page', source_url: 'https://www.tiktok.com/@dana.m.tile' }, { value: 'Clearwater', kind: 'place', why: 'In two bios' },
  { value: 'dmercer1988', kind: 'username', why: 'A handle guessed from the name (very unlikely)' }]).filter(s => !NO.includes(s.value)); }
export async function stop() { await wait(); return {}; }
export async function create() { await wait(); return { slug: SLUG }; }
export async function photo() { await wait(); return {}; }
export async function search() { reveal = 0; await wait(); platforms.forEach(p => { if (p.key === 'youtube') p.status = 'not_checked'; }); return { job: 'mock-search' }; }
const SAME_NAME = [{ url: 'https://records.example/fl/hillsborough/dana-mercer', site: 'Hillsborough County court records', found_by: 'courts', km: 4.2 },
  { url: 'https://records.example/fl/hillsborough/dana-l-mercer', site: 'Hillsborough County court records', found_by: 'courts', km: 4.2 },
  { url: 'https://voters.example/fl/dana-mercer-1971', site: 'Florida voter roll', found_by: 'voters', km: 61 },
  { url: 'https://parcels.example/or/lane/dana-mercer', site: 'Lane County property', found_by: 'parcels', km: 4380 },
  { url: 'https://licenses.example/dana-mercer', site: 'Professional licences', found_by: 'licensing', km: null }];
// Two made-up documents for the demo's record finds: a court page and a licence card (both marked SAMPLE)
const svg = (w, h, body) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${body}</svg>`)}`;
const rows = (x, y, n, w, gap = 16) => Array.from({ length: n }, (_, i) => `<rect x="${x}" y="${y + i * gap}" width="${w * (i % 3 === 2 ? .6 : 1)}" height="6" fill="#9a9aa2"/>`).join('');
const DOCKET = svg(340, 440, `<rect width="340" height="440" fill="#f4f4f1"/><rect x="28" y="30" width="180" height="14" fill="#22232a"/><rect x="28" y="54" width="120" height="8" fill="#6b6b74"/><rect x="28" y="84" width="284" height="2" fill="#22232a"/>${rows(28, 104, 9, 284)}<rect x="28" y="262" width="284" height="2" fill="#22232a"/>${rows(28, 282, 7, 284)}<text x="312" y="418" text-anchor="end" font-family="sans-serif" font-size="20" font-weight="700" fill="#c9c9cf">SAMPLE</text>`);
const CARD = svg(430, 270, `<rect width="430" height="270" rx="18" fill="#e9eef2"/><rect width="430" height="54" rx="18" fill="#2b4a66"/><rect y="30" width="430" height="24" fill="#2b4a66"/><rect x="24" y="78" width="120" height="150" fill="#b8c2cc"/><circle cx="84" cy="130" r="28" fill="#8794a1"/><path d="M40 228c0-34 20-52 44-52s44 18 44 52z" fill="#8794a1"/>${rows(168, 86, 6, 230, 22)}<text x="406" y="250" text-anchor="end" font-family="sans-serif" font-size="20" font-weight="700" fill="#aab3bc">SAMPLE</text>`);
export async function pageShot(slug, url) { await wait(900); return { shot: /licen/.test(url) ? CARD : DOCKET }; }
let reveal = Infinity; // during a mock search: how many sites have answered so far, so the radar fills in like the real thing
const ASKS = [{ id: 'relative:rhea-vell', kind: 'relative', name: 'Rhea Vell', relation: 'mother', said: 'possible mother', photo: face(344), answer: null,
    reasons: [{ where: 'comment', label: 'Calls them “my daughter”', text: 'Commented “So proud of my daughter” on March 9, 2025', url: 'https://facebook.example/dana.mercer.71/posts/41?comment=2' }, { where: 'circle', label: 'In their friends list', text: 'Rhea Vell is in the friends list of the possible Facebook account', url: 'https://facebook.example/dana.mercer.71' }] },
  { id: 'relative:hb', kind: 'relative', name: '@hberthelson', said: 'possible relative or friend', answer: null, accounts: [{ url: 'https://instagram.example/hberthelson', photo: 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" fill="#c3d9e7"/><circle cx="48" cy="38" r="17" fill="#5f87a3"/><path d="M14 96c3-24 17-34 34-34s31 10 34 34z" fill="#5f87a3"/></svg>') }],
    reasons: [{ where: 'comment', text: 'Commented on 3 posts on the possible Instagram account', url: 'https://instagram.example/hberthelson', posts: ['https://instagram.example/p/garden-bed'] }] }, // someone around their posts, with a picture and a post to open
  { id: 'relative:kit-vell', kind: 'relative', name: 'Kit Vell', relation: 'child', said: 'possible child', minor: true, answer: null, reasons: [{ where: 'circle', label: 'Tagged in family photos', text: 'Tagged in 4 photos on the possible Facebook account', url: 'https://facebook.example/dana.mercer.71/photos' }, { where: 'video', text: 'A video posted April 12, 2025 says: “My kid Kit turned nine today.”', url: 'https://tiktok.example/@danamercer/video/3' }] }, // rank b952aa3's shape: no label, where says it came from a video
  { id: 'alias:dana-whitfield', kind: 'alias', name: 'Dana Whitfield', said: 'possible other name', answer: null, reasons: [{ where: 'name', label: 'Possible other name', text: 'An archived copy of the Facebook profile from June 2, 2019 shows the name Dana Whitfield', url: 'https://archive.example/2019/dana.mercer.71' }] }];
export async function answerAsk(slug, a, yes) { await wait(300); const m = ASKS.find(x => x.id === a.id); if (m) m.answer = yes == null ? null : yes ? 'yes' : 'no'; if (yes == null) return { started: [], found: [], moved: [], job: 'mock-replan' }; if (!yes) return { started: [], found: [], moved: [] };
  return a.kind === 'alias' ? { started: ['Searching Dana Whitfield like the name'], found: [], moved: [] } : { started: ['Reading Rhea Vell’s friends list', 'Looking for accounts she tags or follows'], found: ['https://facebook.example/dana.mercer.fl'], moved: [] }; }
const QUESTIONS = [{ id: 'q1', kind: 'nickname', text: 'Does Dana Mercer go by Dee?', about: [] }, { id: 'q3', kind: 'city', text: 'Has Dana Mercer lived in Ocala, FL or Denver, CO?', options: ['Ocala, FL', 'Denver, CO'], about: [] }, { id: 'q2', kind: 'relative', text: 'Who are Dana Mercer’s close relatives, and which city does each live in?', about: [] }];
// "Not right" on one clue line, as rank's /results shows it (7203b0d): the tie stays on the account, flagged off and counting for nothing
export async function clueOff(slug, clue, undo) { await wait(200); const q = String(clue.quote || '').slice(0, 80);
  for (const c of platforms.flatMap(p => p.candidates)) for (const t of c.ties || []) { const words = t.quote || t.line || t.text || '';
    if ((t.type || t.kind) !== clue.type || !q || !words.startsWith(q)) continue;
    if (undo && t.off) { Object.assign(t, t.was); delete t.off; delete t.was; }
    else if (!undo && !t.off) Object.assign(t, { was: { for: t.for, strong: t.strong, label: t.label }, off: true, for: false, strong: false, type: clue.type, quote: words, label: 'Marked not right' }); }
  return { off: platforms.flatMap(p => p.candidates).flatMap(c => (c.ties || []).filter(t => t.off).map(t => ({ url: c.url, type: t.type, quote: t.quote }))) }; }
export async function undoQuestion(slug, id) { await wait(200); const i = ANSWERED.findIndex(x => x.id === id); if (i < 0) throw Object.assign(new Error('No such answer'), { status: 400 }); const [a] = ANSWERED.splice(i, 1); if (a.q) QUESTIONS.unshift(a.q); return { id, status: 'undone', removed: a.added }; }
const ANSWERED = []; // her past answers, newest first
export async function question() { await wait(200); return { question: QUESTIONS[0] || null, gaps: [], answered: structuredClone(ANSWERED) }; }
export async function answerQuestion(slug, body) { await wait(300); const q = QUESTIONS.shift(), added = body.dismiss ? [] : q?.kind === 'nickname' && /^y/i.test(body.answer) ? ['name: Dee Mercer'] : q?.kind === 'relative' ? [`relative: ${body.answer}`] : q?.kind === 'city' && body.answer !== 'No' ? [`place: ${body.answer}`] : [];
  ANSWERED.unshift({ id: body.id, text: q?.text || null, answer: body.dismiss ? null : body.answer, added, status: body.dismiss ? 'dismissed' : 'answered', q }); return { id: body.id, status: body.dismiss ? 'dismissed' : 'answered', added }; }
// One account up close: any account the mock holds, the ones a follow job added later included
export async function account(slug, url) { await wait(250); const c = platforms.flatMap(p => p.candidates).find(x => x.url === url);
  if (!c) throw Object.assign(new Error('Not found'), { status: 404 });
  return { info: [['Name', c.name], ['Username', c.handle && `@${c.handle}`], ['Bio', c.bio]].filter(([, v]) => v), sources: ['the name search'], shot: pic(200, c.handle || c.name || 'Profile') }; }
export async function clueTypes() { await wait(100); const x = await import('./mock-cluetypes.js'); return { types: x.TYPES, groups: x.GROUPS, directions: x.DIRECTIONS }; }
export async function sources() { await wait(150); const row = (name, label, group, holds, more = {}) => ({ name, label, group, holds, kinds: ['name'], what: `${label}.`, ...more });
  return { sources: [row('circle', 'Circle', 'people', 'People around them'), row('courts_fl', 'Florida court cases', 'records', 'Court cases', { record_kind: 'court', state: 'FL' }), row('fec', 'Political donations', 'records', 'Political donations', { record_kind: 'donor' }),
    row('holehe', 'Holehe', 'contact', 'Email and phone checks', { kinds: ['email'] }), row('instagram', 'Instagram', 'accounts', 'Accounts', { site: 'instagram', kinds: ['handle'] }), row('licences', 'Licences', 'records', 'Licences', { record_kind: 'licence' }),
    row('maigret', 'Maigret', 'accounts', 'Accounts', { kinds: ['handle'], sites: 500 }), row('websearch', 'Web search', 'web', 'Web search', { kinds: ['email', 'handle', 'name', 'phone'] })],
    counts: { accounts: 2, records: 3, people: 1, contact: 1, web: 1 }, total: 507 }; } // maigret is one tool that checks 500 sites: `sites` is how many
export async function coverage() { await wait(150); return { pairs: 42, asked: 31, found: 9, failed: 2, never: 9, left_out: ['linkedin'], untried: [{ source: 'court_fl', kind: 'name', seed: 'Dana Whitfield', status: 'never' }, { source: 'tiktok', kind: 'handle', seed: 'dmercer_tile', status: 'never' }, { source: 'websearch', kind: 'email', seed: 'dlm87@example.net', status: 'failed' }], routes_left: ['voter roll'] }; }
export async function results() { await wait(300); return { asks: reveal >= 3 ? structuredClone(ASKS) : [], subject: 'Dana Mercer', platforms: structuredClone(platforms).map((p, i) => i < reveal ? p : { ...p, status: 'not_checked', candidates: [] }), same_name_records: structuredClone(SAME_NAME).slice(0, reveal === Infinity ? 9 : Math.max(0, reveal - 4)) }; }
export async function decide(slug, url, decision) {
  await wait(150);
  for (const p of platforms) for (const c of p.candidates) if (c.url === url) c.confirmed = decision === 'them' ? true : decision === 'not them' ? false : null;
  if (decision !== 'them') return { decision, job: 'mock-replan', following: false, moved: [] }; // steer re-plans after a no or an undo
  return { decision, job: 'mock-follow', moved: platforms.flatMap(p => p.candidates).filter(c => c.url !== url && c.confirmed == null).slice(0, 1).map(c => ({ url: c.url, from: 0.5, to: 0.8 })) }; // the follow job (below) plays what the choice found
}
export async function trail() {
  await wait(); return [{ ts: '2026-11-28T15:00:02Z', text: 'Started from her name, birth date and town.' }, { ts: '2026-11-28T15:00:09Z', text: 'Found @danamercer on Instagram from her name and town.' },
    { ts: '2026-11-28T15:00:15Z', text: 'Her Instagram bio names Luis Mercer; his Facebook friends list led to hers.' }, { ts: '2026-11-28T15:00:31Z', text: 'The handle danamercer led to dmercer_fl on TikTok.' }];
}
export async function live() { await wait(); return { sources: [{ source: 'Instagram', count: '1 found' }, { source: 'Facebook', count: '2 found' }, { source: 'Public records', count: '3 found' }] }; }
export async function collect() { await wait(); return { job: 'mock-collect' }; }
// A made-up clip for the demo's video moments: four seconds of a dot crossing a card, recorded from a canvas here
let CLIP = '';
const CLIP_READY = new Promise(done => { if (typeof MediaRecorder === 'undefined' || typeof document === 'undefined') return done(); try {
  const cv = Object.assign(document.createElement('canvas'), { width: 180, height: 320 }), x = cv.getContext('2d'), rec = new MediaRecorder(cv.captureStream(20), { mimeType: 'video/webm' }), parts = []; let n = 0;
  const paint = () => { x.fillStyle = '#3d2b52'; x.fillRect(0, 0, 180, 320); x.fillStyle = '#ff5c7c'; x.beginPath(); x.arc(20 + (n * 3) % 140, 160 + 60 * Math.sin(n / 9), 16, 0, 7); x.fill(); x.fillStyle = '#fff'; x.font = '600 15px sans-serif'; x.fillText(`0:0${Math.floor(n / 20)}`, 12, 26); };
  rec.ondataavailable = e => parts.push(e.data); rec.onstop = () => { CLIP = URL.createObjectURL(new Blob(parts, { type: 'video/webm' })); done(); };
  paint(); rec.start(); const iv = setInterval(() => { n++; paint(); if (n >= 80) { clearInterval(iv); rec.stop(); } }, 50);
} catch { done(); /* no recorder here: the demo's moments stay pictures */ } });
const clipped = r => CLIP && r.kind !== 'caption' && r.id % 2 === 0 ? { ...r, clip: r.id % 4 === 0 ? `${CLIP}#t=1,3` : CLIP } : r;
export async function reel(slug, q) { await CLIP_READY; await wait(q ? 200 : 400); const t = (q || '').toLowerCase(); return structuredClone(t ? REEL.filter(r => [r.sentence, r.quote, r.caption, ...r.categories].join(' ').toLowerCase().includes(t)) : REEL).map(clipped); }
export async function hit(slug, id, status) { await wait(120); const r = REEL.find(x => x.id === +id); if (r) r.status = status; return { ok: true }; }
export async function sentence(slug, id, text) { await wait(120); const r = REEL.find(x => x.id === +id); if (r) r.sentence = text; return { ok: true }; }
// Pictures of different shapes (square, 4:5, 16:9, a tall video cover), so the Fetch sheet shows true proportions
const shot = (hue, w, h) => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${hue},55%,62%)"/><stop offset="1" stop-color="hsl(${hue + 50},50%,30%)"/></linearGradient></defs><rect width="${w}" height="${h}" fill="url(#g)"/><circle cx="${w * .72}" cy="${h * .3}" r="${Math.min(w, h) * .13}" fill="rgba(255,255,255,.35)"/><path d="M0 ${h} L${w * .35} ${h * .55} L${w * .6} ${h * .8} L${w * .8} ${h * .62} L${w} ${h * .85} L${w} ${h} Z" fill="rgba(0,0,0,.28)"/></svg>`);
const SHAPES = [[400, 400], [400, 500], [640, 360], [360, 640], [400, 400], [360, 640], [500, 400]];
const FETCHED = Array.from({ length: 72 }, (_, i) => ({ url: `https://instagram.example/f/${i}`, posted_at: new Date(Date.UTC(2026, 2, 6 + i)).toISOString(), text: '', platform: ['Instagram', 'TikTok', 'Facebook'][i % 3], thumb: shot(20 + i * 23, ...SHAPES[i % SHAPES.length]) }));
let fetched = -1; // during a mock fetch: how many of FETCHED are saved so far
export async function posts(slug) { await wait(); if (slug === 'media-demo') return { posts: structuredClone(PULLED) }; return { posts: fetched < 0 ? structuredClone(POSTS) : FETCHED.slice(0, fetched) }; }
export async function circleStart() { await wait(400); return { job: 'mock-circle' }; }
export const familyStart = circleStart;
export async function circle() {
  await wait(); return {
    people: [{ name: 'Luis Mercer', relation: 'Spouse', photo: face(30), why: 'In 41 of her posts' }, { name: 'Kayla Brooks', relation: 'Friend', photo: face(280), why: 'Tags her in lake trips' }, { name: 'Tampa Bay Tile', relation: 'Employer', photo: face(90), why: 'Named on the claim' }],
    by_others: [{ text: 'Kayla posted Dana carrying a kayak on May 2.', url: 'https://instagram.example/kayla/p/9' }],
    showing_up: [{ text: 'Brandon Lake boat ramp, most Saturdays' }], home_area: { text: 'Brandon, FL, near Lakeview Dr' },
    routine: [{ text: 'Gym check-ins Monday and Thursday evenings' }], days: [{ text: 'Busiest on weekends' }], side_jobs: [{ text: 'Sells garden beds on Marketplace', url: 'https://facebook.example/marketplace/1' }],
  };
}
let S = { firm: 'Example Investigations', investigator: 'the investigator', licence: 'FL C-0000000', contact: 'investigator@example.com', timezone: 'America/New_York', pixelate_children: false, records_always: true, faces_always: true, archives_always: true, variants_always: true, emails_always: true, deep_always: false, layout: '', confidentiality: '', logo: false };
export async function settings() { await wait(); return { ...S }; }
export async function saveSettings(b) { await wait(); S = { ...S, ...b }; return { ...S }; }
export async function logo() { await wait(); S.logo = true; return { ...S }; }
let accs = [['instagram', 'connected', '2026-12-01T20:00:00Z', 'dana.mercer'], ['facebook', 'reconnect', '2026-11-12T20:00:00Z'], ['x', 'not_connected'], ['tiktok', 'connected', '2026-12-02T14:00:00Z'],
  ['threads', 'not_connected'], ['linkedin', 'not_connected'], ['snapchat', 'not_connected'], ['youtube', 'not_connected']].map(([platform, status, last_used, handle]) => ({ platform, status, last_used: last_used || null, handle: handle || null, connect: ['instagram', 'facebook', 'tiktok'].includes(platform) }));
export async function accounts() { await wait(); return structuredClone(accs).map(x => x.platform === 'facebook' ? { ...x, message: 'Facebook signed Hunt out. Click Connect.' } : x.platform === 'tiktok' ? { ...x, paused: { reason: 'TikTok wants a quick check. Tap through it and Hunt carries on.', tab: 'mock-tiktok' } } : x); }
// Connect: username "code" asks for a code, "check" needs a human check, password "wrong" fails; anything else connects
export async function connect(p, b) {
  await wait(700); const a = accs.find(x => x.platform === p);
  if (b.password === 'wrong') return { status: 'wrong', message: `${p[0].toUpperCase() + p.slice(1)} said the username or password is wrong.` };
  if (b.username === 'code') { a.pending = 'dana.mercer'; const n = p[0].toUpperCase() + p.slice(1); return { status: 'code', message: `${n} sent you a code.`, how: `the 6-digit code ${n} texted to the phone ending 43` }; }
  if (b.username === 'check') return { status: 'human', tab: `mock-${p}` };
  Object.assign(a, { status: 'connected', handle: b.username, last_used: new Date().toISOString() }); return { status: 'connected', handle: b.username };
}
export async function connectCode(p) { await wait(500); const a = accs.find(x => x.platform === p); Object.assign(a, { status: 'connected', handle: a.pending || 'you', last_used: new Date().toISOString() }); return { status: 'connected', handle: a.handle }; }
export async function disconnect(p) { await wait(); accs.find(a => a.platform === p).status = 'not_connected'; return { ok: true }; }
export async function browserOpen(platform) { await wait(); return { tab: `mock-${platform}` }; }
let clicks = [];
const PAUSED = {}; // Help Hunt: sites waiting on her in the mock; a click in the panel clears the page
export async function browserTabs() { await wait(200); return { tabs: [], paused: structuredClone(PAUSED) }; }
export async function browserInput(tab, ev) { if (ev.type === 'click') { for (const [k, p] of Object.entries(PAUSED)) if (p.tab === tab) delete PAUSED[k]; } if (ev.type === 'click') clicks.push([ev.x, ev.y]); if (ev.type === 'text' || ev.type === 'key') typed += ev.text || (ev.key === 'Backspace' ? '\b' : ''); return { ok: true }; }
let typed = '';
export async function browserClose(tab) { const p = tab.replace('mock-', ''); const a = accs.find(x => x.platform === p); if (a && clicks.length) { a.status = 'connected'; a.last_used = new Date().toISOString(); } clicks = []; typed = ''; return { ok: true }; }
export async function startDownload() { await wait(); return { job: 'mock-download' }; }
export async function startSummary(slug) { return startDownload(slug); }
const PULLED = POSTS.map((x, i) => ({ ...x, id: i + 1, source: x.platform, account_url: `https://${x.platform.toLowerCase()}.example/dana.mercer`, media: i % 3 ? [] : [{ kind: 'video' }], url: i % 3 ? x.url : `https://tiktok.example/@dana/video/${i}` }));
let pickedIds = null;
const PULL_PIC = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" fill="#e7c3cf"/><circle cx="48" cy="38" r="17" fill="#a8667f"/><path d="M14 96c3-24 17-34 34-34s31 10 34 34z" fill="#a8667f"/></svg>');
export async function stills(slug) { await wait(); if (slug === 'media-private') return { since: '2026-02-01', stills: [], accounts: [{ url: 'https://instagram.example/kayla.o', handle: 'kayla.o', pic: null }] }; if (slug === 'media-starting') return { since: '2026-02-01', stills: [], accounts: [{ url: 'https://instagram.example/dana.mercer', handle: 'dana.mercer', pic: PULL_PIC }] }; return { accounts: [{ url: 'https://instagram.example/dana.mercer', handle: 'dana.mercer', pic: PULL_PIC }], since: '2026-02-01', stills: PULLED.filter(p => p.posted_at >= '2026-02-01').flatMap(p => {
  const n = p.id % 5 === 0 ? 3 : 1; // every fifth post is a post of several: one tile per photo
  return Array.from({ length: n }, (_, i) => ({ post_id: p.id, item: i, of: n, kind: p.media.length && !i ? 'video' : 'photo', clip: p.media.length && !i ? 'dev/mock-clip.mp4' : null, frame: null, thumb: i ? pic(60 + p.id * 7 + i * 40) : p.thumb,
    posted_at: p.posted_at, platform: p.platform, handle: 'dana.mercer', url: p.url })); }) }; }
export async function frame(slug, b) { await wait(); return b; }
export async function repull() { await wait(400); return { job: 'mock-pull' }; }
export async function pull() { await wait(400); return { slug: 'media-demo', job: 'mock-pull', accounts: [], skipped: [] }; }
export async function picked(slug, ids) { await wait(); if (ids) pickedIds = ids; return { posts: pickedIds, since: '2026-02-01' }; }
export async function quickscan(b) { await wait(400); return { slug: SLUG, job: 'mock-collect', accounts: b.links, skipped: [] }; }
export async function quickscanOptions() { await wait(); return { look_for: [['activity', 'physical activity'], ['lifting', 'lifting or carrying'], ['sport', 'sport'], ['walks', 'walks'], ['travel', 'travel'], ['other_job', 'another job'], ['driving', 'driving'], ['injury', 'the injury']].map(([key, label]) => ({ key, label })) }; }
export async function sanitize(file) { await wait(1200); if (/\.doc$/i.test(file.name)) throw Object.assign(new Error('Save it as .docx first, then drop it again.'), { status: 400 }); return { name: `clean-${file.name}`, url: '#', removed: 42, by_kind: { NAME: 14, DOB: 3, ADDRESS: 8, PHONE: 6, EMAIL: 4, CLAIM: 5, SSN: 2 }, notes: [] }; }
let MENTIONS = {};
const MENTIONS_DONE = { ran_at: '2026-12-04T10:12:00', mentions: [
  { where: 'tampabaytimes.example', title: 'Brandon garden club wins county prize', date: '2026-05-16', text: 'Members including Dana Mercer of Brandon, who works at Tampa Bay Tile, built the raised beds over two weekends.', url: 'https://tampabaytimes.example/garden-club', quote: 'Members including Dana Mercer of Brandon, who works at Tampa Bay Tile, built the raised beds over two weekends.', tie_quote: 'Mercer, a tile setter at Tampa Bay Tile, said the beds took two weekends.', read: { status: 'read' }, saved: { png: 'evidence/abc.png' }, ties: [{ kind: 'city', value: 'Brandon' }, { kind: 'employer', value: 'Tampa Bay Tile' }], tier: 'tied', keep: null },
  { where: 'Florida Division of Corporations (business filing)', title: 'Mercer Garden Beds LLC', date: '2026-06-02', text: 'MERCER GARDEN BEDS LLC, registered agent Dana L Mercer, Brandon FL', url: 'https://sunbiz.example/mercer-garden-beds', ties: [{ kind: 'matched', value: 'matched' }], tier: 'tied', keep: null },
  { where: 'brandonrunners.example', title: '5K results', date: '2026', text: 'Dana Mercer, Brandon, 31:04. Luis Mercer, Brandon, 28:40.', url: 'https://brandonrunners.example/5k', read: { status: 'blocked', why: 'the page shows a sign-in wall; the search snippet is kept as the quote' }, ties: [{ kind: 'relative', value: 'Luis Mercer' }], tier: 'tied', keep: null }],
  name_and_city: Array.from({ length: 4 }, (_, i) => ({ where: 'people.example', title: 'Dana Mercer in Brandon', date: null, text: 'Dana Mercer, Brandon FL', url: `https://people.example/${i}`, ties: [{ kind: 'city', value: 'Brandon' }], tier: 'name and city' })),
  name_only: Array.from({ length: 30 }, (_, i) => ({ where: 'news.example', title: 'Dana Mercer', date: '2019-03-0' + (i % 9 + 1), text: `Dana Mercer of Ohio ${i}`, url: `https://news.example/${i}`, ties: [], tier: 'name only' })) };
export async function mentions() { await wait(); return structuredClone(MENTIONS); }
export async function mentionsRun() { await wait(); MENTIONS = structuredClone(MENTIONS_DONE); return { job: 'mock-mentions' }; }
export async function mentionKeep(slug, url, keep) { await wait(150); const m = (MENTIONS.mentions || []).find(x => x.url === url); if (m) m.keep = keep; return { url, keep }; }
let rk = 'social', opts = { preserve_videos: false, person_word: 'the subject' };
const ACCTS = [{ url: 'https://instagram.example/danamercer', site: 'Instagram', handle: 'danamercer', posts: 64, keep: false }, { url: 'https://tiktok.example/@dmercer_fl', site: 'TikTok', handle: 'dmercer_fl', posts: 31, keep: false, hidden: true }];
export async function reportOptions(slug, b) { await wait(); if (b?.person_word && /fraud|liar|cheat/i.test(b.person_word)) throw Object.assign(new Error('The report can only describe the person, not judge them: try “the claimant” or their name.'), { status: 400 }); if (b) opts = { ...opts, ...b, person_word: b.person_word === '' ? 'the subject' : b.person_word ?? opts.person_word }; return { ...opts, videos: { worth: 14, line: '14 videos may be worth preserving.' } }; }
export async function next() { await wait(); return { note: 'Instagram @danamercer and TikTok @dmercer_fl share a photo posted a day apart. Next, Hunt reads the links in the TikTok bio.', updated: '2026-12-04T15:00:00Z',
  moves: [{ text: 'Read the Instagram bio and its link page', status: 'done', found: 1 }, { text: 'Tried the handle dmercer_fl on 12 sites', status: 'done', found: 2, why: 'it is on her TikTok and rare' },
    { text: 'Compared the profile photos', status: 'done', found: null }, { text: 'Read the TikTok bio links', status: 'running', found: null }],
  brief: { who: '2 possible accounts for Dana Mercer fit together (Instagram, TikTok).',
    fits: [{ account: 'Instagram @danamercer', url: 'https://instagram.example/danamercer', why: 'The same photo is posted on both accounts, March 3, 2025 and March 4, 2025.' },
      { account: 'TikTok @dmercer_fl', url: 'https://tiktok.example/@dmercer_fl', why: 'The bio shows the month and day of the date of birth in the file (6/14).' }],
    ruled_out: [{ account: 'Facebook @dana.mercer.co', url: 'https://facebook.example/dana.mercer.co', why: 'The bio shows Denver, Colorado; the file lists no address there.' }],
    leads: [{ id: 'l1', text: 'Sinker', kind: 'nickname', platforms: ['Facebook', 'Instagram'], posts: 4, status: 'checking',
        moves: [{ text: 'Search “Sinker” with Brandon, FL', status: 'running' }],
        post_urls: ['https://instagram.example/p/1', 'https://instagram.example/p/7', 'https://facebook.example/dana.mercer.71/posts/3', 'https://facebook.example/dana.mercer.71/posts/9'] },
      { id: 'l2', text: 'Brandon Lanes', kind: 'venue', moves: [{ text: 'Look up Brandon Lanes league pages', status: 'done', found: 1 }], found: 1, platforms: ['Instagram'], posts: 3, status: 'done', post_urls: ['https://instagram.example/p/2', 'https://instagram.example/p/4', 'https://instagram.example/p/5'] },
      { id: 'l3', text: 'Tampa Bay Tile', kind: 'employer', moves: [{ text: 'Search Tampa Bay Tile staff pages', status: 'done' }], platforms: ['Facebook'], posts: 2, status: 'nothing', post_urls: ['https://facebook.example/dana.mercer.71/posts/11', 'https://facebook.example/dana.mercer.71/posts/12'] }],
    family: [{ who: 'rmercer62', relation: 'mother', confidence: 'high', evidence: [{ quote: 'Happy birthday to my baby girl, love you!', url: 'https://instagram.example/p/3' }, { quote: 'Proud of you sweetheart, love mom', url: 'https://facebook.example/dana.mercer.71/posts/5' }] },
      { who: 'jmercer_88', relation: 'relative (shares the surname)', confidence: 'low', evidence: [{ quote: 'see you sunday', url: 'https://instagram.example/p/6' }] }],
    unknown: ['No relatives in the file, so friends lists can’t confirm an account.'],
    next: [{ action: 'search', value: 'Dana Mercer Tampa', why: 'the name and the city together are uncommon: Facebook name + city first' }] } }; }
let SEEN = false;
export async function watchDue() { await wait(); return { count: 1, changed: SEEN ? 0 : 1, line: SEEN ? '1 case is due a check' : '1 case changed',
  cases: [{ slug: SLUG, label: 'Dana Mercer', every_days: 30, every: 'every month', next: '2026-12-01', due: true, changed: !SEEN,
    news: SEEN ? [] : ['a new possible account on Instagram', '2 new posts on TikTok since the date of loss', 'the Bluesky account’s bio changed', 'the X account can’t be found'] }] }; }
export async function watchSeen() { await wait(); SEEN = true; return { marked: 4 }; }
let WATCH = { on: true, every_days: 30, next: '2026-12-28' };
export async function watch() { await wait(); return structuredClone(WATCH); }
export async function setWatch(slug, days) { await wait(300); const n = new Date(); n.setDate(n.getDate() + days); WATCH = days ? { on: true, every_days: days, next: n.toISOString().slice(0, 10) } : { on: false, every_days: null, next: null }; return structuredClone(WATCH); }
export async function keepAccounts() { await wait(); return { from_default: '2026-03-05', accounts: structuredClone(ACCTS) }; }
export async function keepAccount(slug, url, keep, from) { await wait(300); const a = ACCTS.find(x => x.url === url); if (a) { a.keep = keep; a.from = keep ? from || '2026-03-05' : null; } return { url, keep, from: a?.from ?? null, kept: keep ? (a.from === 'all' ? a.posts : Math.round(a.posts * 0.4)) : 0 }; }
export async function reportKind(slug, kind) { await wait(); if (kind) rk = kind; return { kind: rk, kinds: [{ id: 'social', title: 'Social Media Investigation' }, { id: 'mining', title: 'Internet Mining Search' }, { id: 'profile', title: 'Profile report' }] }; } // 'profile' is the newer layout: the picker shows whatever kinds the server lists
export async function useTemplate(kind) { await wait(600); return { kind, title: 'Template', headings: ['Synopsis', 'Accounts', 'Findings', 'Conclusion'] }; }
export async function feedback() { await wait(); return { ok: true }; }

// A job's events, played out over a few seconds
export async function job(id, emit) {
  if (id === 'mock-pull-starting') { emit({ type: 'source', source: 'Instagram', status: 'running', note: 'reading the profile' }); await wait(600000); return; }
  if (id === 'mock-pull-private') { emit({ type: 'source', source: 'Instagram', status: 'running', note: 'covers saved' }); await wait(2600); emit({ type: 'source', source: 'Instagram', status: 'private', note: '', profile: { handle: 'kayla.o', name: 'Kayla O.', bio: 'Tampa · dog mom · 🌴' } }); emit({ type: 'stage', stage: 'done' }); emit({ type: 'done', ok: true }); return; }
  if (id === 'mock-circle') { for (const text of ['Reading the relatives on file', 'Looking for their accounts', 'Reading who tags them']) { emit({ type: 'stage', stage: 'circle', text }); await wait(1200); } emit({ type: 'done', ok: true }); return; }
  if (id === 'mock-mentions') { await wait(1800); emit({ type: 'done', ok: true }); return; }
  if (id === 'mock-download') {
    for (const [stage, text] of [['report', 'Writing the report'], ['exhibits', 'Making the exhibits'], ['pdf', 'Printing the PDF']]) { emit({ type: 'stage', stage, text }); await wait(1400); }
    emit({ type: 'stage', stage: 'pdf', text: 'The PDF is ready', url: 'mock-report.html' }); // the PDF on its own, before the zip
    emit({ type: 'stage', stage: 'zip', text: 'Packing every saved file' }); await wait(1400);
    emit({ type: 'stage', stage: 'ready', text: 'Ready', url: '', files: 14 }); emit({ type: 'done', ok: true }); return;
  }
  if (id === 'mock-replan') { (async () => { await wait(900); emit({ type: 'stage', stage: 'planning' }); emit({ type: 'log', message: 'Dropping what only that account pointed to.' }); await wait(2500); emit({ type: 'log', message: 'Searching again from the accounts you chose.' }); await wait(2500); emit({ type: 'done' }); })(); return; }
  if (id === 'mock-follow') { // search's follow job after "That's them": its steps, two accounts found from the pick (one could be them, one not sure yet), then {type: follow}
    const x = platforms.find(p => p.key === 'x'), yt = platforms.find(p => p.key === 'youtube'), add = (p, c) => { if (!p.candidates.some(o => o.url === c.url)) { p.candidates.push(c); p.status = 'found'; } };
    await wait(1200); emit({ type: 'log', message: 'Reading the account again for what leads on.' });
    await wait(2200); emit({ type: 'log', message: 'Searching from the handle in its bio.' });
    add(x, cand('https://x.example/dmercer_tile', 'dmercer_tile', 'Dana Mercer', 250, 0.81, 'The handle in the chosen account’s bio.', [{ type: 'handle', quote: 'Bio links @dmercer_tile', url: 'https://x.example/dmercer_tile' }]));
    emit({ type: 'account', site: 'X', url: 'https://x.example/dmercer_tile' });
    await wait(2600); add(yt, cand('https://youtube.example/@tampabaytile', 'tampabaytile', 'Tampa Bay Tile', 45, 0.52, 'Linked from the chosen account.'));
    emit({ type: 'account', site: 'YouTube', url: 'https://youtube.example/@tampabaytile' });
    await wait(9000); emit({ type: 'follow', learned: [{ kind: 'employer', text: 'works at Tampa Bay Tile', quote: 'Estimator at Tampa Bay Tile', url: 'https://instagram.example/danamercer' }, { kind: 'city', text: 'lives in Tampa', quote: 'Tampa, FL', url: 'https://instagram.example/danamercer' }], digging: ['searching Tampa Bay Tile staff pages', 'searching the name with Tampa'], started: ['read it again as hers and searched the 2 accounts it names', "searched its username 'danamercer' on every site"], new: ['https://x.example/dmercer_tile', 'https://youtube.example/@tampabaytile'], moved: [] }); emit({ type: 'done', ok: true }); return;
  }
  if (id === 'mock-search' || id === 'mock-search-slow') { // slow: a site that never answers, the search still running
    const steps = [{ type: 'stage', stage: 'asking' }, ...platforms.map(p => ({ type: 'source', source: p.name, status: p.status, found: p.candidates.length }))];
    reveal = 0;
    emit({ type: 'source', source: 'websearch', seed: 'Dana Mercer', status: 'running' });
    for (const [i, s] of steps.entries()) { await wait(900); if (s.type === 'source') reveal++; emit(s);
      if (i === 4) { emit({ type: 'move', status: 'running', text: 'dmercer_fl, from the Instagram bio' }); emit({ type: 'source', source: 'maigret', seed: 'dmercer_fl', status: 'running' }); } // a handle found on the way: Hunt follows it
      if (i === 6) emit({ type: 'source', source: 'court_fl', seed: 'Dana Mercer', status: 'done', found: 2 });
      if (i === 8) emit({ type: 'source', source: 'licence_fl', seed: 'Dana Mercer', status: 'done', found: 1 }); }
    if (id === 'mock-search-slow') return;
    reveal = Infinity;
    // two phases (search af6fb5c): first results, then relatives, records and the detective, and a late account
    emit({ type: 'stage', stage: 'done', first_pass: true });
    emit({ type: 'people_search', links: PEOPLE_LINKS });
    PAUSED.whitepages = { reason: 'Whitepages wants a person to confirm it’s not a robot. Open it in the live panel and clear it', tab: 'mock-whitepages', since: new Date().toISOString() };
    emit({ type: 'needs_human', platform: 'whitepages', reason: PAUSED.whitepages.reason, tab: 'mock-whitepages' });
    PAUSED['site:www2.miamidadeclerk.example'] = { reason: 'The court site shows an “are you human” check', tab: 'mock-clerk', since: new Date().toISOString() };
    emit({ type: 'needs_human', platform: 'site:www2.miamidadeclerk.example', site: 'Miami-Dade Clerk of Courts', url: 'https://www2.miamidadeclerk.example/ocs/', reason: PAUSED['site:www2.miamidadeclerk.example'].reason, tab: 'mock-clerk' });
    await wait(1500); emit({ type: 'source', source: 'circle', seed: 'Dana Mercer', status: 'running' });
    await wait(1500); emit({ type: 'source', source: 'court_fl', seed: 'Dana Mercer', status: 'running' });
    await wait(1500); emit({ type: 'move', text: 'Read the Instagram bio and its link page', status: 'done' });
    emit({ type: 'lead', id: 'l1', status: 'done', found: 2 });
    await wait(1500);
    const x = platforms.find(p => p.key === 'x');
    if (!x.candidates.length) { x.candidates.push(cand('https://x.example/danamercer_fl', 'danamercer_fl', 'Dana Mercer', 88, 0.71, 'Found through her sister Kayla’s follows.')); x.status = 'found'; }
    emit({ type: 'account', site: 'X', url: 'https://x.example/danamercer_fl' });
    await wait(2500); emit({ type: 'done', ok: true });
  } else {
    const total = 1030, lanes = [['Instagram @danamercer', 'https://instagram.example/danamercer', 640], ['TikTok @dmercer_fl', 'https://tiktok.example/@dmercer_fl', 310], ['Facebook dana.mercer.71', 'https://facebook.example/dana.mercer.71', 80]];
    emit({ type: 'stage', stage: 'collecting' }); fetched = 0;
    for (const [source, seed] of lanes) emit({ type: 'source', source, seed, status: 'running', found: 0, checked: 0, note: 'listing posts' });
    await wait(900);
    for (let k = 1; k <= 8; k++) { // the three accounts save at once
      await wait(450); fetched = Math.min(FETCHED.length, k * 9);
      for (const [source, , n] of lanes) emit({ type: 'source', source, status: 'running', saved: Math.round(n * k / 8), total: n, note: `${Math.round(n * k / 8).toLocaleString('en-US')} of ${n.toLocaleString('en-US')} saved` });
      emit({ type: 'collect', saved: Math.round(total * k / 8), total });
    }
    for (const [source, seed, n] of lanes) emit({ type: 'source', source, seed, status: 'done', found: n, checked: n, note: `${n.toLocaleString('en-US')} posts saved` });
    emit({ type: 'needs_human', platform: 'instagram', tab: 'mock-instagram' });
    emit({ type: 'stage', stage: 'scanning' });
    emit({ type: 'notice', message: NOTICE_WARMING, at: Date.now() / 1000 });
    for (let i = 1; i <= 16; i++) { await wait(420); emit({ type: 'scan', checked: Math.round(410 * i / 16), total: 410 });
      if (i === 5) emit({ type: 'lead', id: 'l2', text: 'Brandon Lanes', status: 'checking' });
      if (i % 3 === 0) { const r = REEL[i]; emit({ type: 'hit', thumb: FETCHED[i * 2].thumb, said: r.quote, what: r.sentence, clip: i % 2 ? '' : CLIP, platform: r.platform, posted_at: r.posted_at }); } }
    fetched = -1;
    emit({ type: 'done', ok: true });
  }
}
// The live panel's picture: a drawn sign-in page that shows her clicks and typing
export async function frames(tab, onFrame) {
  const cv = document.createElement('canvas'); cv.width = 1000; cv.height = 640; const g = cv.getContext('2d');
  const name = tab.replace('mock-', '');
  for (let i = 0; i < 2000; i++) {
    g.fillStyle = '#fafafa'; g.fillRect(0, 0, 1000, 640);
    g.fillStyle = '#fff'; g.strokeStyle = '#ddd'; g.fillRect(330, 90, 340, 420); g.strokeRect(330, 90, 340, 420);
    g.fillStyle = '#222'; g.font = '600 34px sans-serif'; g.textAlign = 'center'; g.fillText(name[0].toUpperCase() + name.slice(1), 500, 160);
    g.font = '16px sans-serif'; g.fillStyle = '#888'; g.fillText('Practice page (mock): click and type', 500, 196);
    g.strokeRect(360, 230, 280, 44); g.strokeRect(360, 290, 280, 44); g.textAlign = 'left'; g.fillStyle = '#222';
    g.fillText(typed.replace(/.\b/g, '').slice(-28) || 'Phone, username or email', 372, 258); g.fillStyle = '#999'; g.fillText('Password', 372, 318);
    g.fillStyle = '#0095f6'; g.fillRect(360, 360, 280, 44); g.fillStyle = '#fff'; g.textAlign = 'center'; g.fillText('Log in', 500, 388);
    for (const [x, y] of clicks.slice(-5)) { g.beginPath(); g.arc(x, y, 9, 0, 7); g.fillStyle = 'rgba(255,45,85,.6)'; g.fill(); }
    onFrame({ data: cv.toDataURL('image/jpeg', 0.8).split(',')[1], w: 1000, h: 640 });
    await wait(400);
  }
}

// Google and X lookups (Settings → Optional sign-ins)
const LOOK = { google: { installed: true, connected: false, message: '' }, x: { installed: true, accounts: ['lookups1'], message: '' } };
export async function lookups() { await wait(); return structuredClone(LOOK); }
export async function googleIn(encoded) { await wait(); LOOK.google.connected = !!encoded.trim(); LOOK.google.account = 'Dana Example'; return { connected: LOOK.google.connected, message: '' }; }
export async function googleOut() { await wait(); LOOK.google.connected = false; return { connected: false }; }
export async function xIn(name, cookies) {
  await wait();
  if (!/auth_token=/.test(cookies) || !/ct0=/.test(cookies)) throw new Error('Paste a cookie line with auth_token and ct0');
  const n = name || `account${LOOK.x.accounts.length + 1}`; LOOK.x.accounts.push(n); return { ok: true, name: n };
}
export async function xOut(name) { await wait(); LOOK.x.accounts = LOOK.x.accounts.filter(a => a !== name); return { accounts: LOOK.x.accounts }; }

// People-search sites (Check people-search sites): the prefilled links, and what a pasted page gave
const PEOPLE_LINKS = [['TruePeopleSearch', 'https://www.truepeoplesearch.example/results?name=Dana%20Mercer&citystatezip=Brandon%2C%20FL'],
  ['FastPeopleSearch', 'https://www.fastpeoplesearch.example/name/dana-mercer_brandon-fl'], ['ThatsThem', 'https://thatsthem.example/name/Dana-Mercer/Brandon-FL'],
  ['IDCrawl', 'https://www.idcrawl.example/dana-mercer']].map(([site, url]) => ({ site, url }));
const PEOPLE_READ = [{ site: 'TruePeopleSearch', listings: 9, fitting: 1, status: 'done', seeds: [{ kind: 'location', value: 'Riverview, FL' }] },
  { site: 'FastPeopleSearch', listings: 6, fitting: 2, status: 'done', seeds: [{ kind: 'phone', value: '(813) 555-0142' }, { kind: 'email', value: 'dmercer71@mail.example' }] },
  { site: 'ThatsThem', listings: 0, fitting: 0, status: 'human' }, { site: 'IDCrawl', status: 'reading' }];
export async function captures() { await wait(); return { captures: [
  { ts: '2026-12-05T21:04:00+00:00', kind: 'page', platform: 'TruePeopleSearch', url: 'https://truepeoplesearch.example/find/dana-mercer', people_search: { addresses: 1, relatives: 2, possible: '418 Alder Ct, Dayton, OH 45402', agreed: 2, agreed_by: ['TruePeopleSearch', 'FastPeopleSearch'], seeds: 2 } },
  { ts: '2026-12-05T20:58:00+00:00', kind: 'page', platform: 'FastPeopleSearch', url: 'https://fastpeoplesearch.example/dana-mercer', people_search: { addresses: 1, relatives: 0, possible: null, agreed: 1, agreed_by: ['FastPeopleSearch'], seeds: 0 } },
  { ts: '2026-12-05T20:51:00+00:00', kind: 'page', platform: 'Whitepages', url: 'https://whitepages.example/name/Dana-Mercer', people_search: { addresses: 0, relatives: 0, possible: null, seeds: 0 } },
  { ts: '2026-12-05T20:40:00+00:00', kind: 'page', platform: 'Facebook', url: 'https://facebook.example/dana.mercer.71', posts: 12, added: 4 }] }; }
export async function peopleSearch() { await wait(); return { links: PEOPLE_LINKS, read: structuredClone(PEOPLE_READ) }; }
export async function peoplePaste(slug, site, text) {
  await wait(700);
  if (!text.trim()) throw new Error('paste the page’s text, or its saved HTML');
  PEOPLE_READ.push({ site, listings: 6, fitting: 2 });
  return { listings: 6, fitting: 2, job: 'mock-search', seeds: [{ kind: 'location', value: 'Riverview, FL' }, { kind: 'location', value: 'Valrico, FL' },
    { kind: 'phone', value: '(813) 555-0142' }, { kind: 'email', value: 'dmercer71@mail.example' }] };
}

export async function towns(q) { const known = ['orlando', 'phoenix', 'tampa', 'austin', 'denver', 'miami', 'mesa', 'columbus']; return { towns: q.split(',').filter(n => known.includes(n.trim().toLowerCase())) }; }
