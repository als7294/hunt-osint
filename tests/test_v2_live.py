"""Self-check for the Live investigation screen . Run: uv run python test_v2_live.py

The API against a fictional case, then state.js (what every word and number on the screens is worked out from) under node,
if it's installed. Nothing leaves the machine.
"""

import json
import os
import shutil
import subprocess
import atexit
import shutil
import tempfile
import warnings
from pathlib import Path
from types import SimpleNamespace

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402

BASE = "http://127.0.0.1:8127"
c = TestClient(server.make_app("t", 8127), base_url=BASE, follow_redirects=False).__enter__()
assert c.get("/api/live/active").status_code == 403, "the sign-in comes first"
c.get("/login?t=t")
case = Case.create("Okafor claim (sample)", "a fictional check", kind="insurance", reference="T-9", look_for=["lifting", "a red kayak"])
case.add_seeds([Seed("name", "Rae Okafor"), Seed("location", "Tucson, AZ"), Seed("dob", "1980-02-03")])
live = lambda: c.get(f"/api/cases/{case.name}/live").json()

d = live()
assert (d["subject"], d["meta"], d["purpose"], d["reference"], d["phase"], d["job"]) == ("Rae Okafor", ["Tucson, AZ"], "Insurance claim", "T-9", "new", None), d
assert [x["key"] for x in d["checks"]] == ["lifting", "a red kayak"] and d["checks"][0]["label"] == "lifting or carrying" and d["checks"][1]["label"] == "a red kayak"
assert any(p["source"] == "fec" for p in d["plan"]) and d["records"] is True  # public records are on unless she turns them off
assert c.post(f"/api/cases/{case.name}/records", json={"on": False}, headers={"origin": BASE}).json() == {"on": False, "states": ["AZ"]}
assert not any(p["source"] == "fec" for p in live()["plan"])
assert c.post(f"/api/cases/{case.name}/records", json={"on": True}, headers={"origin": BASE}).json() == {"on": True, "states": ["AZ"]}
d = live()
assert any(p["source"] == "fec" and p["runs"] == 1 for p in d["plan"]) and d["labels"]["fec"] == "FEC donors"
assert any(p["source"] == "courts_az" for p in d["plan"]) and not any(p["source"] == "courts_fl" for p in d["plan"])
assert "1980" not in json.dumps({k: d[k] for k in ("subject", "meta")})  # a birth date isn't printed in the header

case.audit("search", {"seeds": []})
assert live()["phase"] == "stopped"  # began and never finished
case.add_run("fec", Seed("name", "Rae Okafor"), "found", 2, 1, "")
case.audit("search finished", {})
d = live()
assert d["phase"] == "review" and d["runs"][0]["source"] == "fec" and d["runs"][0]["posts"] is False and d["runs"][0]["found"] == 2
case.add_run("bluesky", Seed("url", "https://bsky.test/rae"), "found", 12, 12, "")
assert live()["runs"][1]["posts"] is True and live()["runs"][1]["source"] == "Bluesky"
case.add_run("apify-instagram", Seed("url", "https://www.instagram.com/rae"), "found", 7, 7, "")
assert [(r["source"], r["posts"]) for r in live()["runs"]][2] == ("Instagram (via Apify)", True)
assert c.get(f"/api/cases/{case.name}/live/apify").status_code == 404  # no money anywhere in the app (d8539d7)
case.audit("scan", {})
assert live()["phase"] == "ready"
case.audit("search", {})
case.audit("search finished", {})
assert live()["phase"] in ("ready", "review")  # same-second audits; a later search is covered by the next line
case.db.execute("update audit set ts = '2999-01-01T00:00:00+00:00' where action = 'search finished'")
assert live()["phase"] == "review", "a newer search needs confirming again"

c.app.app.state.jobs["j1"] = SimpleNamespace(id="j1", slug=case.name, kind="search", state="running", finished=False)
d = live()
assert d["phase"] == "searching" and d["job"]["id"] == "j1" and d["job"]["started"], d
assert c.get("/api/live/active").json()["jobs"] == [{"slug": case.name, "subject": "Rae Okafor", "kind": "search"}]
c.app.app.state.jobs["j1"].kind = "recheck"
assert live()["phase"] == "busy" and c.get("/api/live/active").json()["jobs"] == []  # the pill is for searches and scans
c.app.app.state.jobs["j1"].finished = True
assert c.get("/api/cases/nobody-here/live").status_code == 404
for f in ("screens/check.js", "state.js"):
    assert c.get(f"/v2/{f}").status_code == 200, f

NODE = r"""
import assert from 'node:assert';
const S = await import(process.argv[1]);
// plain words, never a percentage
assert.equal(S.likeness(0.92).text, 'Strong fit'); assert.equal(S.likeness(55).text, 'Possible fit'); assert.equal(S.likeness(0.1).text, 'Weak fit');
assert.equal(S.likeness(null).text, 'Not checked yet');
const plats = [{ key: 'instagram', status: 'found', candidates: [{ url: 'a', score: 0.5 }, { url: 'b', score: 0.9 }] },
  { key: 'strava', name: 'Strava', status: 'found', candidates: [{ url: 'c', score: 0.95, confirmed: false }, { url: 'd', score: 0.2, confirmed: true }] }];
assert.deepEqual(S.ranked(plats).map(c => c.url), ['d', 'b', 'a', 'c']);           // confirmed, then best, then ruled out
const g = S.grouped(plats);
assert.equal(g.main.length, 8); assert.equal(g.main[1].status, 'not_checked'); assert.deepEqual(g.other.map(p => p.key), ['strava']);
const p = S.progress(plats, true);
assert.equal(p.text, 'Checked 2 of 9 sites · 4 possible accounts · 1 chosen'); assert.equal(p.confirmed, 1);
assert.equal(S.daysAfter(94), '94 days after the injury'); assert.equal(S.daysAfter(-1), '1 day before the injury'); assert.equal(S.daysAfter(0), 'The day of the injury');
assert.equal(S.when('2026-03-05'), 'Mar 5, 2026');                                 // a bare date is that day, not UTC midnight
const f = { name: 'Rae Okafor', dob: '1990-01-02', address: 'Tucson, AZ', limits: 'lift', people: 'Ann Okafor, sister\nBo Lee', extra: '@rae_o rae@example.test' };
const q = S.query(f);
assert.deepEqual(q.subject.people, [{ name: 'Ann Okafor', relation: 'sister' }, { name: 'Bo Lee', relation: '' }]);
assert.ok(q.q.includes('Rae Okafor') && q.q.includes("can't lift") && q.q.includes('Ann Okafor (sister)'));
assert.deepEqual(S.seeds(f), ['name:Rae Okafor', 'dob:1990-01-02', 'address:Tucson, AZ', '@rae_o', 'rae@example.test']);
const fm = { name: ['Dana Lee Mercer', 'Dana Smith'], handle: ['@dmercer_fl'], email: ['a@example.test', 'b@example.test'], phone: ['8135550100'], address: ['1 Oak St, Brandon, FL', 'Tampa, FL'] };
assert.deepEqual(S.seeds(fm), ['name:Dana Lee Mercer', 'name:Dana Smith', 'address:1 Oak St, Brandon, FL', 'address:Tampa, FL', 'email:a@example.test', 'email:b@example.test', 'phone:8135550100', 'username:dmercer_fl']);
const qm = S.query(fm); assert.equal(qm.subject.name, 'Dana Lee Mercer'); assert.deepEqual(qm.subject.addresses, ['1 Oak St, Brandon, FL', 'Tampa, FL']);
assert.ok(qm.q.startsWith('Dana Lee Mercer; also Dana Smith, a@example.test, b@example.test, 8135550100, @dmercer_fl'), qm.q);  // no limit of three
// "Anything else": whole emails, links, handles and phones; a bare word is a username; phrases are never cut into words
assert.deepEqual(S.seeds({ extra: 'Dorian James Vell\n(480) 555-0143, dv@example.net @movingmandv https://x.example/@dv\nworks at Sample Moving Co\ndvell_moves' }),
  ['(480) 555-0143', 'dv@example.net', '@movingmandv', 'https://x.example/@dv', 'dvell_moves']);
let l = S.freshLive();
for (const e of [{ type: 'stage', stage: 'collecting' }, { type: 'collect', saved: 412, total: 1030 }, { type: 'scan', checked: 38, total: 100 }]) S.reduceLive(l, e);
assert.equal(S.liveLine(l), '412 of 1,030 saved · 38 of 100 reviewed');
S.reduceLive(l, { type: 'error', message: 'stopped' }); assert.ok(l.done && l.error === 'stopped');
const old = S.fromOldResults({ people: [{ own: true, confirmed: true, name: 'Rae', summary: 's', accounts: [{ url: 'u', site: 'Twitter', handle: 'rae', verdict: 'likely' }] }] });
assert.deepEqual(old.platforms[0].key, 'x'); assert.equal(old.platforms[0].candidates[0].confirmed, true);
const reel = S.fromHits('c', [{ id: 3, what: 'Lifting a box', category: 'lifting', p: 0.8, file: 'evidence/ab.jpg', blur: true, days_after: 69 }], 'box');
const m = S.fromReel({ moments: [{ hit_id: null, media_id: 4, t0: 2, source: 'Instagram', caption: 'cap', children: [[0, 0, .1, .1]], who: 'subject' }] })[0];
assert.deepEqual([m.id, m.key, m.platform, m.sentence, m.child_faces, m.who], [null, '4-2', 'Instagram', 'cap', true, 'him']);
assert.equal(S.fromReel({ moments: [], indexed: { rows: 0 } }).indexed, 0);
assert.equal(reel[0].thumb, '/evidence/c/ab.jpg');
const ci = S.fromCircle({ people: [{ name: 'Ann', relation: 'sister', source_url: 'u', quote: 'q', minor: false }], showing_up: [{ handle: 'bo', url: 'v', count: 3 }],
  home_area: [{ place: 'Ocala', posts: 4 }], routine: { hours: Array.from({ length: 24 }, (_, h) => h === 19 ? 5 : 0), days: { Sat: 4, Fri: 2, Mon: 0 } }, days: [{ text: 'Jul 4, beach', urls: ['w'] }] });
assert.deepEqual([ci.people[0].why, ci.people[0].url], ['q', 'u']); assert.equal(ci.showing_up[0].text, '@bo shows up with them in 3 posts');
assert.equal(ci.home_area[0].text, 'Ocala (4 posts)'); assert.equal(ci.routine[0].text, 'Posts most on Sat and Fri, around 7 pm'); assert.equal(ci.days[0].url, 'w');
assert.deepEqual(S.fromCircle({}).people, []);
const ms = [{ id: 1, posted_at: '2026-04-14T15:00:00Z', days_after: 40, categories: ['injury', 'talks'], quote: 'my back' }, { id: 2, posted_at: '2026-04-14T18:00:00Z', days_after: 40, categories: ['lifting', 'face'] },
  { id: 3, posted_at: '2026-05-01T15:00:00Z', days_after: 57, categories: ['sport'] }, { id: 4, posted_at: '2026-02-01T15:00:00Z', days_after: -32, categories: ['injury', 'talks'] }, { id: 5, categories: ['sport', 'talks'] }];
assert.deepEqual(S.reelCounts(ms), { talks: 2, activity: 3, face: 1, all: 5 });              // a spoken "went to the gym" is physical, not "talking about it"
assert.deepEqual(S.reelCounts(Object.assign([...ms], { counts: { all: 300, activity: 40, face: 12, talks: 250 } })), { talks: 2, activity: 40, face: 12, all: 300 });
assert.deepEqual(S.byDay(ms).map(d => [d.key, d.items.map(m => m.id)]), [['2026-05-01', [3]], ['2026-04-14', [1, 2]], ['2026-02-01', [4]], ['', [5]]]);  // after the loss newest first, then before, then undated
const mc = [{ categories: ['about_case', 'talks'] }, { categories: ['about_case'], kind: 'caption' }, { categories: ['sport', 'talks'] }];
assert.equal(S.reelCounts(mc).talks, 2);                                                      // footage's about_case, said or written
assert.equal(S.reelCounts(Object.assign([...mc], { counts: { about_case: 90, injury_talks: 90, talks: 250 } })).talks, 90);
assert.deepEqual(S.byDay([{ day: '2026-04-14', posted_at: '2026-04-15T02:00:00Z', days_after: 40 }]).map(d => d.key), ['2026-04-14']);  // the server's own day wins
assert.equal(S.byDay(ms)[1].label, 'Tuesday, April 14, 2026'); assert.equal(S.byDay(ms)[3].label, 'Date not known');
assert.equal(S.clock(14), '0:14'); assert.equal(S.clock(125), '2:05');
assert.deepEqual(S.profile('instagram.com/rae_o'), { url: 'https://instagram.com/rae_o', site: 'Instagram', handle: 'rae_o' });
assert.equal(S.profile('https://www.tiktok.com/@rae.o?lang=en').handle, 'rae.o'); assert.equal(S.profile('https://www.linkedin.com/in/rae-o/').handle, 'rae-o');
assert.equal(S.profile('https://www.facebook.com/profile.php?id=1000').handle, '1000'); assert.equal(S.profile('jet ski'), null); assert.equal(S.profile('x.com/rae').site, 'X');
const ck = S.fromChecklist([{ key: 'x', status: 'several', candidates: [{ url: 'a', decision: null, confirmed: false, photo: 'https://pbs.example/p.jpg' }, { url: 'b', decision: 'not him', confirmed: false }, { url: 'c', decision: 'him', confirmed: true, photo: '/avatars/c.jpg' }] }]);
assert.deepEqual(ck.platforms[0].candidates.map(c => [c.confirmed, c.photo || '']), [[null, ''], [false, ''], [true, '/avatars/c.jpg']]);
assert.deepEqual(S.ranked(ck.platforms).map(c => c.url), ['c', 'a', 'b']);
// the Check screen: the set (confirmed, then what fits with it), the others worth a look, the rest folded by site
const tk = { url: 't', score: 1, confirmed: true, handle: 'rae_o', name: 'Rae O' };
const sl = S.shortlist([{ key: 'tiktok', name: 'TikTok', status: 'found', candidates: [tk] },
  { key: 'instagram', status: 'found', candidates: [{ url: 'a', score: 0.9, handle: 'rae_o', name: 'Rae Okafor' }, { url: 'b', score: 0.1 }, { url: 'd', score: 0.8, confirmed: false }, { url: 'j', score: 0.9, handle: 'rae_o', name: 'Jason Pike' }] },
  { key: 'other', status: 'found', candidates: [{ url: 'e', score: 0.99, handle: 'rae_o' }, { url: 'f', score: 0.2, tier: 'set' }] }], 'Rae Okafor');
assert.deepEqual([sl.set.map(c => c.url), sl.top.map(c => c.url), sl.out.map(c => c.url)], [['t', 'a', 'f'], ['j', 'e'], ['d']]); // name + handle fits; a handle alone, or another person's name, doesn't; the server's tier wins
assert.deepEqual(sl.sites.find(s => s.key === 'instagram').more.map(c => c.url), ['b']); assert.equal(sl.sites.at(-1).name, 'Smaller sites');
const tj = S.ties({ url: 'j', handle: 'rae_o', name: 'Jason Pike' }, [{ ...tk, platformName: 'TikTok' }], 'Rae Okafor');
assert.deepEqual(tj.map(t => [t.kind, t.for]), [['name', false], ['handle', true]]); assert.equal(tj[0].text, "The page's name is Jason Pike, not Rae Okafor");
assert.deepEqual(S.ties({ ties: [{ kind: 'face', for: true, text: 'x' }] }).map(t => t.kind), ['face']);
assert.deepEqual(S.ties({ ties: [{ kind: 'handle', for: true, text: "Username 'rae_o' is fairly distinctive (taken on 85 of 1295 sites checked)" }, { kind: 'name', for: true, text: "Name 'Rae Okafor' matches 'Rae Okafor'" },
  { kind: 'place', for: true, text: "Bio says 'Tucson' is in the same region as 'Tucson, AZ' (read as Arizona, United States)" }] }).map(t => t.text),
  ["The page's name is Rae Okafor, the name you typed", "Bio says 'Tucson' is in the same region as 'Tucson, AZ'"]);  // the server's ties, tidied: no bracketed counts, nothing about her own handle                 // the server's ties pass straight through
assert.equal(S.blurb({ facts: ['330.8K followers'], clues: [] }), '330.8K followers · Nothing to compare');
assert.equal(S.ranked([{ key: 'other', name: 'Other sites', candidates: [{ url: 'https://www.strava.com/x' }] }])[0].platformName, 'strava.com'); assert.equal(reel[0].child_faces, true); assert.equal(S.fromHits('c', reel, 'ladder').length, 0);
"""
if node := shutil.which("node"):
    state = Path(__file__).parent.parent / "hunt/static/v2/state.js"
    r = subprocess.run([node, "--input-type=module", "-e", NODE.replace("process.argv[1]", json.dumps(state.as_uri()))], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
print("ok")
