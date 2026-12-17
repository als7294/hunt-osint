"""Self-check for the identity analysis: handle guesses, pivots, the account graph, namesake
separation, profile-photo matching, the face check's guardrails and learning from decisions.
Run: uv run python test_analysis.py (add --extra face for the face models)

Offline, synthetic data only. The CLIP and face-model checks run only if the weights are cached;
the face check's fixtures are generated cartoons and, if cached, public-domain NASA portraits.
"""

import hashlib
import json
import os
import random
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it: the learning store goes here

from hunt import face, graph, learning, match, pivot, similar  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402

# Handle guesses: the usual patterns first, nicknames and middle initials included, capped
g = pivot.username_guesses("Dorian Vell")
assert g[0] == "dorianvell" and len(g) == 10, g
assert {"dorianvell", "dvell", "dorian.vell", "dorian_vell", "vell.dorian", "dorianv"} <= set(g), g
assert {"robsmith", "bobsmith"} <= set(pivot.username_guesses("Robert Smith")), pivot.username_guesses("Robert Smith")
assert "djvell" in pivot.username_guesses("Dorian James Vell")
assert pivot.username_guesses("Dr. José Núñez-García Jr.")[0] == "josenunezgarcia"
assert pivot.username_guesses("Cher") == ["cher"] and pivot.username_guesses("") == []

# Profile links: the handle comes from the path, or the subdomain on blog hosts; not from org pages
assert pivot._profile("https://www.linkedin.com/in/jane-doe-42/") == ("LinkedIn", "jane-doe-42")
assert pivot._profile("x.com/janedoe") == ("Twitter", "janedoe")
assert pivot._profile("https://janedoe.github.io") == ("GitHub", "janedoe")
assert pivot._profile("https://bsky.app/profile/janedoe.bsky.social") == ("Bluesky", "janedoe")
assert pivot._profile("https://linkedin.com/company/acme") == ("LinkedIn", None)
assert pivot._profile("https://janedoe.dev") == (None, None)


def cand(site, url, p, attrs, seed=("username", "jdoe")):
    return {"site": site, "url": url, "probability": p, "verdict": "likely" if p >= 0.55 else "unlikely",
            "seed": {"kind": seed[0], "value": seed[1]}, "attrs": attrs}


# Suggestions: new seeds from likely profiles only, minus what the case has, strongest first
report = {
    "subject_seeds": [{"kind": "username", "value": "jdoe"}, {"kind": "name", "value": "Jane Doe"},
                      {"kind": "email", "value": "jane.doe@example.org"}],
    "candidates": [
        cand("GitHub", "https://github.com/jdoe", 0.9, {
            "fullname": "Jane Doe", "email": "jane@janedoe.dev", "twitter_username": "janedoe_tw",
            "bio": "Engineer. Find me at https://janedoe.dev or @janed_codes. I like node.js",
            "links": ["https://twitter.com/jdoe", "https://www.linkedin.com/in/jane-doe-42/", "https://github.com/jdoe?tab=repos"],
            "other_usernames": ["janed"], "image": "https://avatars.githubusercontent.com/u/1?v=4"}),
        cand("Gravatar", "https://gravatar.com/janedoe42", 0.8, {"fullname": "Jane Doe"},
             seed=("email", "jane.doe@example.org")),
        cand("Reddit", "https://reddit.com/user/jdoe", 0.1, {"bio": "mail me: other@example.net, @someoneelse"}),
    ],
}
s = pivot.suggestions(report)
values = [x["value"] for x in s]
assert set(values) == {"jane@janedoe.dev", "janedoe42", "janedoe_tw", "jane-doe-42", "https://janedoe.dev", "janed", "janed_codes"}, values
# no jdoe (known), no node.js, nothing from the unlikely Reddit; an @mention is likely someone else's: last, saying so
assert values[0] in ("jane@janedoe.dev", "janedoe42") and values[-1] == "janed_codes", values
assert "someone else" in s[-1]["why"]
by = {x["value"]: x for x in s}
assert by["janedoe_tw"]["kind"] == "username" and by["janedoe_tw"]["source_url"] == "https://github.com/jdoe"
assert by["https://janedoe.dev"]["kind"] == "url" and by["jane@janedoe.dev"]["kind"] == "email"
assert by["janedoe42"]["why"] == "the possible Gravatar account is named 'janedoe42'", by["janedoe42"]
assert not pivot.suggestions(report, min_p=0.95)
report["candidates"][0]["decision"], report["candidates"][2]["decision"] = "not him", "him"  # decisions beat scores
assert {x["value"] for x in pivot.suggestions(report)} == {"janedoe42", "other@example.net", "someoneelse"}
# A relative's handle or email in a bio is a lead too, after the subject's own and saying whose it may be
married = {"subject_seeds": [], "candidates": [cand("X", "https://x.com/jdoe", 0.9, {
    "bio": "Married to @ines_vell. My wife's email is ines@example.com. Mine: jane@janedoe.dev"})]}
got = pivot.suggestions(married)
assert got[0]["value"] == "jane@janedoe.dev" and {x["value"] for x in got[1:]} == {"ines_vell", "ines@example.com"}, got
assert all("someone else" in x["why"] for x in got[1:])

# Namesakes: two people both use "jdoe" and the same display name. Jane links her accounts and
# reuses one photo; the other Jane Doe reuses another. A shared name, @mentions of the same handle
# and the same employer link connect them only weakly, so they must come out as two people.
jane = "jane@janedoe.dev"
cands = [
    cand("GitHub", "https://github.com/jdoe", 0.9, {"fullname": "Jane Doe", "website": "https://janedoe.dev",
                                                     "twitter_username": "jdoe", "bio": "ex-@acme, now https://acme.com"}),
    cand("Twitter", "https://twitter.com/jdoe", 0.5, {"name": "Jane Doe", "links": ["https://janedoe.dev"]}),
    cand("Keybase", "https://keybase.io/jdoe", 0.4, {"fullname": "Jane Doe", "email": jane, "links": ["twitter.com/jdoe"]}),
    cand("Gravatar", "https://gravatar.com/jdoe", 0.3, {"gravatar_email_md5_hash": hashlib.md5(jane.encode()).hexdigest()}),
    cand("Instagram", "https://instagram.com/jdoe", 0.45, {"fullname": "Jane Doe", "website": "https://acme.com",
                                                            "bio": "photos by @acme"}),
    cand("Flickr", "https://flickr.com/people/jdoe", 0.3, {"fullname": "Jane Doe", "website": "https://janedoephoto.com"}),
    cand("Reddit", "https://reddit.com/user/jdoe", 0.2, {"links_found": ["https://janedoephoto.com/about"],
                                                         "website": "https://janedoephoto.com"}),
    cand("Twitch", "https://twitch.tv/acme", 0.2, {}, seed=("username", "acme")),
]
photos = {frozenset(("https://github.com/jdoe", "https://twitter.com/jdoe/")): 0.96,  # similar.matches() output
          frozenset(("https://instagram.com/jdoe", "https://flickr.com/people/jdoe")): 0.93}
g = graph.build(cands, photos)
strong = {frozenset((e["a"], e["b"])): e for e in g["edges"] if e["strong"]}
assert frozenset(("https://github.com/jdoe", "https://twitter.com/jdoe")) in strong  # names it, photo, website
assert strong[frozenset(("https://gravatar.com/jdoe", "https://keybase.io/jdoe"))]["kind"] == "gravatar"
assert not any({"https://github.com/jdoe", "https://instagram.com/jdoe"} == {e["a"], e["b"]} and e["strong"] for e in g["edges"])
assert {"name", "shared site", "mention"} <= {e["kind"] for e in g["edges"] if not e["strong"]}
people = graph.people(g)
groups = [set(p["sites"]) for p in people]
assert groups[:2] == [{"GitHub", "Twitter", "Keybase", "Gravatar"}, {"Instagram", "Flickr", "Reddit"}], groups
assert groups[2:] == [{"Twitch"}], groups  # both mention @acme and link acme.com: that joins nothing
first = people[0]
assert first["name"] == "Jane Doe" and first["probability"] == 0.9 and first["accounts"][0] == "https://github.com/jdoe"
assert any("same personal website https://janedoe.dev" in r for r in first["reasons"]), first["reasons"]
assert "Gravatar is tied to jane@janedoe.dev by its Gravatar hash, the email Keybase lists" in first["reasons"]
assert not any("display name" in r for p in people for r in p["reasons"])  # weak edges never explain a group
assert any("same profile photo" in r for r in people[1]["reasons"]), people[1]["reasons"]
assert people[2]["reasons"] == ["no strong link to any other account found"]

# Evidence for match.score: strong edges to a likely account, one hop, with the weight and why
ev = graph.evidence(g, {"https://github.com/jdoe"})
assert set(ev) == {"https://twitter.com/jdoe"}, ev  # Keybase links to Twitter, not GitHub: no second hop
tw = ev["https://twitter.com/jdoe"]
assert {t for _, t, _ in tw} == {"link", "photo"} and all(w >= 2.0 for w, _, _ in tw)  # each counts as a second identifier
assert all(r.endswith("; GitHub is a likely match") for _, _, r in tw), tw

# Two links one way are not "each other"; a link back is
one_way = [cand("GitHub", "https://github.com/jdoe", 0.9, {"twitter_username": "jdoe", "links": ["https://x.com/jdoe"]}),
           cand("Twitter", "https://twitter.com/jdoe", 0.5, {})]
assert [e["why"] for e in graph.build(one_way)["edges"]] == ["GitHub names the Twitter account 'jdoe'"]
one_way[1]["attrs"]["website"] = "https://github.com/jdoe"
assert [e["why"] for e in graph.build(one_way)["edges"]] == ["Twitter and GitHub link to each other"]

# An exact re-post found by dHash (no CLIP score) reads as such
g2 = graph.build(cands[:2], {frozenset(("https://github.com/jdoe", "https://twitter.com/jdoe")): None})
assert [e["why"] for e in g2["edges"] if e["kind"] == "avatar"] == ["GitHub and Twitter use the same profile photo (an exact re-post)"]

# Same photo, pixel check alone (no model): a crop and a padded copy line up, a different picture
# doesn't, and a thumbnail too small to tell never matches
from PIL import Image, ImageOps  # noqa: E402
from huggingface_hub import try_to_load_from_cache  # noqa: E402


def picture(seed):
    """Smooth random texture, as in test_photo.py."""
    r = random.Random(seed)
    small = Image.new("RGB", (16, 12))
    small.putdata([tuple(r.randrange(256) for _ in range(3)) for _ in range(16 * 12)])
    return small.resize((320, 240), Image.Resampling.BICUBIC)


a, other = picture(1), picture(2)
crop = a.crop((16, 12, 304, 228)).resize((160, 120))
padded = ImageOps.expand(a, border=(60, 20), fill="white")
assert min(similar.aligned(a, crop), similar.aligned(a, padded)) >= similar.ALIGN_MIN, (similar.aligned(a, crop), similar.aligned(a, padded))
assert similar.aligned(a, other) < similar.ALIGN_MIN, similar.aligned(a, other)
assert similar.aligned(a, a.resize((32, 24))) == -1.0

# With CLIP, if the weights are cached (loads CLIP once). CLIP alone scores these two different
# textures ~0.99, above the crop: the pixel check is what keeps them apart.
if isinstance(try_to_load_from_cache(similar.MODEL, "config.json"), str):
    m = similar.matches({"a": a, "crop": crop, "padded": padded, "other": other})
    assert set(m) == {frozenset(("a", "crop")), frozenset(("a", "padded")), frozenset(("crop", "padded"))}, m
else:
    print("CLIP weights not cached: skipped the CLIP check")

# Learning: nothing until MIN_EACH decisions each way; then the evidence types that told "him"
# from "not him" weigh more, and the ones that didn't weigh less. No names or URLs are stored.
c = Case("learning test", "self-check")
rnd = random.Random(5)
assert learning.match_scales() == {} and learning.versions()["match"]["version"] == "default"


def decide(n, him, start=0):
    """Username: the same either way (uninformative). Name: right 80% of the time, but hand-set as if
    ~99% (overstated). Place: a small hand-set weight, yet only ever seen on him (understated)."""
    for k in range(start, start + n):
        name = 6.5 if (rnd.random() < 0.8) == him else -6.6
        place = [("+1.0 place", "place")] if him and rnd.random() < 0.7 else []
        reasons = [(f"{rnd.choice([3.2, 5.8]):+.1f} username", "username"), (f"{name:+.1f} name", "name"),
                   ("+13.3 the investigator confirmed it", "confirmed")] + place
        cand = {"url": f"https://example.com/u{k}-{him}", "reasons": [r for r, _ in reasons], "tags": [t for _, t in reasons]}
        learning.record(c, cand, "him" if him else "not him", face={"score": 0.7 if him else 0.1, "model": face.MODEL,
                        "quality": {"face_px": 120, "sharpness": 500, "yaw": 3}}, face_shown=k % 2 == 0)


decide(10, True)
decide(10, False)
assert learning.match_scales() == {}, "too few decisions to learn from"
decide(30, True, 10)
decide(30, False, 10)
scales = learning.match_scales()
assert set(scales) == {"username", "name", "place"}, scales  # never "confirmed"
assert scales["name"] < 1 and scales["username"] < 1 < scales["place"], scales
v = learning.versions()
assert v["match"]["decisions"] == 80 and v["match"]["version"].startswith("m-") and v["face"]["learned_buckets"] == ["good"], v
stored = json.dumps([r for r in learning._rows("select * from decisions")])
assert "example.com" not in stored and "learning test" not in stored  # salted hashes only
learning.set_enabled(False)
assert learning.match_scales() == {} and learning.versions()["face"]["version"] == "default"
learning.record(c, {"url": "https://example.com/x", "reasons": [], "tags": []}, "him")
assert learning._counts()["him"] == 40  # off: nothing recorded
learning.set_enabled(True)
learning.reset()
assert learning._counts() == {"him": 0, "not him": 0, "unsure": 0, "face": 0}
assert [a for _, a, _ in learning._rows("select * from audit")] == ["learning off", "learning on", "learning reset"]

# The face reason is capped at FACE_FOR, and a match is a strong clue: it is the second identifier beside a rare handle
assert learning.face_bits(0.99, {"face_px": 120, "sharpness": 500, "yaw": 0}) <= learning.FACE_FOR
assert learning.face_bits(-0.2, {"face_px": 30}) >= -learning.FACE_AGAINST
rare, subject = Seed("username", "xq7dorianv"), [Seed("username", "xq7dorianv"), Seed("name", "Dorian Vell")]
face_yes = [(9.0, "face", "profile photo shows the same face as your reference photo · 0.71")]
p, verdict, reasons, tags = match.score(rare, "https://example.com/xq7dorianv", {}, subject, extra=face_yes)
assert p > 0.95 and "+4.0 profile photo shows the same face" in reasons[1], (verdict, reasons)
p2, *_ = match.score(rare, "https://example.com/xq7dorianv", {"fullname": "Dorian Vell"}, subject, extra=face_yes)
assert p2 > 0.95, p2  # with a name as the second identifier, the face adds its capped weight

# Records found by name: the name alone barely counts, so namesakes sink; a fact the case knows lifts the right one
name = Seed("name", "John Smith")
subj = [name, Seed("dob", "1981-04-12"), Seed("employer", "Acme Freight")]  # seeds, as typed in the search bar
score = lambda attrs: match.score(name, "", {"fullname": "John Smith", **attrs}, subj)
assert score({})[1] == "very unlikely" and "other people share this name" in score({})[2][0]
assert score({"dob": "04/12/1981"})[1] == "almost certain" and score({"employer": "Acme Freight LLC"})[0] > 0.8
assert score({"age": str(__import__("datetime").date.today().year - 1981)})[1] == "likely"
assert score({"birth_year": "1962"})[1] == "almost no chance" and score({"dob": "1981-05-02"})[0] < 0.1
assert match.score(name, "", {"fullname": "John Smith", "age": "52"}, [name, Seed("age", "43")])[0] < 0.05
assert match.score(name, "", {"fullname": "John Smith", "age": "44"}, [name, Seed("age", "43")])[1] == "likely"
assert match.score(name, "", {"fullname": "John Smith", "dob": "1981-04-12"}, [name], facts={"subject_dob": "1981-04-12"})[1] == \
    "almost certain"  # the report's subject_dob counts too

# Face check: no residence rule; on for every case until it is turned off
c = Case("face test", "self-check")
for where in ("", "US-IL", "GB", "US-AZ"):
    c.set_details(subject_residence=where)
    assert face.gate(c)[0] is True, where
c.set_details(subject_residence="US-WA")
assert c.mhmda is False  # no Washington mode: the attribute stays only for scan.py
c.set_details(subject_residence="US-AZ")

# Face check: on by default, needs a picture of the subject; off after disable(), on again after enable()
assert face.basis(c)
try:
    face.verify(c, "x.jpg")
    raise AssertionError("ran without a reference photo")
except ValueError:
    pass
face.disable(c)
assert face.basis(c) is None
try:
    face.verify(c, "x.jpg")
    raise AssertionError("ran while off")
except PermissionError:
    pass
face.enable(c)
assert face.basis(c)
ref_file = Path(tempfile.mkdtemp()) / "reference.jpg"
picture(9).save(ref_file)
sha = face.add_reference(c, ref_file)
assert [p.name for p in face.references(c)] == [f"{sha}.jpg"] and face.references(c)[0].read_bytes() == ref_file.read_bytes()
face.remove_reference(c, sha)
assert face.references(c) == []
assert face.reason({"match": "unclear", "why": "no face found", "score": None, "quality": {}}) == \
    (0.0, "face", "couldn't compare faces: no face found")
face.disable(c)
assert face.basis(c) is None
# AN11: the only way to compare faces is verify_all on a case; it keeps no template, on disk or in the database
assert not hasattr(face, "compare")
import numpy as np  # noqa: E402

c11 = Case("face template test", "self-check")
c11.set_details(subject_residence="US-AZ")
face.enable(c11, "basis on file")
ref11 = Path(tempfile.mkdtemp()) / "ref.jpg"
picture(3).save(ref11)
face.add_reference(c11, ref11)
saved = (face._faces, face._gate, face._embed)
face._faces = lambda images: [{"image": i, "faces_found": 1, "quality": {"face_px": 100}, "why": None, "aligned": 1}
                              for i in images]
face._gate = lambda faces: None
face._embed = lambda faces: {id(f): np.ones(512) / np.sqrt(512) for f in faces}
snap = lambda: {p: p.stat().st_mtime_ns for root in (c11.dir, Path(os.environ["HUNT_HOME"]))
                for p in root.rglob("*") if p.is_file() and not p.name.startswith("case.db")}
before = snap()
out11 = face.verify_all(c11, [("https://example.com/x", ref11)])
face._faces, face._gate, face._embed = saved
assert out11[0]["result"] == "yes" and snap() == before  # no file added or changed but the case database
cols = [r["type"].lower() for r in c11.rows("select type from pragma_table_info('face_checks')")]
assert "blob" not in cols, cols
row = c11.rows("select * from face_checks")[0]
assert not any(isinstance(v, (bytes, str)) and len(str(v)) > 500 for v in row.values()), row  # no 512 floats stored
assert [r["action"] for r in c.rows("select action from audit") if r["action"] != "face gate"][-4:] == \
    ["face comparison on", "reference photo added", "reference photo removed", "face comparison off"]

# With the models: a generated cartoon and a blank picture never get a score; if the public-domain
# NASA portraits are cached, a crop of one matches it and a different astronaut doesn't.
try:
    face._path(face.EMBEDDER), face._cv2()
    models = True
except face.FaceUnavailable:
    models = False
    print("face models or OpenCV missing: skipped the face-model checks")
if models:
    from PIL import ImageDraw

    cartoon = Image.new("RGB", (256, 256), (40, 120, 200))
    d = ImageDraw.Draw(cartoon)
    d.ellipse((48, 40, 208, 220), fill=(255, 220, 177), outline=(0, 0, 0), width=4)
    for ex in (100, 156):
        d.ellipse((ex - 14, 110, ex + 14, 132), fill="white", outline=(0, 0, 0), width=3)
    d.arc((95, 160, 161, 200), 10, 170, fill=(150, 0, 0), width=5)
    cache = Path.home() / "Hunt/cache/similar-eval"
    titles = {f["title"]: k for k, f in enumerate(json.loads((cache / "portraits.json").read_text()))} if (cache / "portraits.json").exists() else {}
    pick = lambda t: cache / "portraits" / f"{titles[t]:03d}.jpg"
    menon, birch = "File:Anil Menon portrait.jpg", "File:Christina Birch portrait.jpg"
    have = menon in titles and birch in titles and pick(menon).exists() and pick(birch).exists()
    ref = Image.open(pick(menon)).convert("RGB") if have else cartoon
    r = face._compare([ref], [cartoon, Image.new("RGB", (300, 300), "white")]
                     + ([ref.crop((20, 20, ref.width - 20, ref.height - 40)), Image.open(pick(birch))] if have else []))
    assert all(x["score"] is None and x["match"] == "unclear" for x in r[:2]), r[:2]
    if have:
        assert r[2]["match"] == "yes" and r[3]["match"] != "yes", r[2:]
    else:
        print("NASA portraits not cached (scripts/eval_similar.py fetches them): skipped the face-match check")

# Family and associates from what the case holds (fictional people). Names and citations only; a possible
# minor by relationship only; nothing from an account that isn't the subject's; never the subject themself.
subject = [Seed("name", "Dorian Vell"), Seed("address", "12 Alder Lane, Tucson, AZ")]
cands = [
    {"site": "Facebook", "url": "https://facebook.com/dorian.vell", "probability": 0.9, "decision": None,
     "attrs": {"bio": "Married to Ines Vell. Proud dad of 2."}},
    {"site": "Instagram", "url": "https://instagram.com/notdorian", "probability": 0.1, "decision": None, "attrs": {"bio": "my brother Zed"}},
    {"site": "Court", "url": "https://court.example/1", "probability": 0.8, "decision": None,
     "attrs": {"fullname": "Dorian Vell", "caption": "Vell v. Example Builders LLC"}},
    {"site": "Housing", "url": "https://housing.example/2", "probability": 0.1, "decision": None,
     "attrs": {"fullname": "Marta Ruiz", "address": "12 Alder Lane, Tucson, AZ"}},
]
fb = "https://facebook.com/dorian.vell"
posts_ = [
    {"id": 1, "account_url": fb, "url": "https://facebook.com/p/1", "origin": "fetched", "extra": None,
     "text": "Lake day with my brother Dan and my little sister! Back with mom for dinner."},
    {"id": 2, "account_url": fb, "url": "https://facebook.com/p/2", "origin": "fetched", "extra": {"with": "Rafa Ortiz and 2 others"},
     "text": "Feliz cumpleaños a mi hijo Tyler, 9 años ya. Con mi esposa Ines en la playa."},
    {"id": 3, "account_url": "https://instagram.com/notdorian", "url": "https://instagram.com/p/3", "origin": "fetched",
     "extra": None, "text": "my cousin Lena is here"},
    {"id": 4, "account_url": fb, "url": "https://facebook.com/p/4", "origin": "fetched", "extra": None,
     "text": "Gym with Rafa Ortiz and Kim Vell. Dinner with my coworker Sam Lee and Dorian Vell"},
]
r = graph.associates(posts_, cands, subject, [{"id": 1, "media_id": 7, "label": "Dan", "post_id": 1}], case_key="vance")
kids = [p for p in r["people"] if p["minor"]]
by = {p["name"]: p for p in r["people"] if p["name"]}
assert by["Dan"]["labels"] == ["my brother", "marked in a photo"] and by["Dan"]["cites"][0]["ref"] == "E-1"
assert by["Ines Vell"]["labels"] == ["Married to", "mi esposa"] and {c["kind"] for c in by["Ines Vell"]["cites"]} == {"bio", "post"}
unnamed = {p["labels"][0]: p for p in r["people"] if not p["name"] and not p["minor"]}
assert set(unnamed) == {"my little sister", "with mom"} and unnamed["with mom"]["cites"][0]["quote"] == "Back with mom for dinner."
assert by["Sam Lee"]["labels"] == ["my coworker"] and by["Rafa Ortiz"]["labels"] == ["tagged with the subject in 2 posts"]
assert by["Example Builders LLC"]["labels"] == ["co-party"]
# AN6: the seed address is never compared (only the subject's own records' are: test_family.py), and no address in
# any quote
assert "Marta Ruiz" not in by and "12 Alder Lane" not in json.dumps(r)
# AN7: observed wording, never a generated relationship word. "possible relative (…)" may label an entry in the app
# but never appears in the report: test_family.py checks the report
REL = {"mother", "father", "brother", "sister", "parent", "sibling", "partner", "child", "co-worker", "friend"}
assert not any(set(p["types"]) & REL or set(p["labels"]) & REL for p in r["people"])
assert "shares the surname" in by["Kim Vell"]["labels"] and by["Kim Vell"]["confidence"] == 0.6 and by["Kim Vell"]["tree"] == "relative"
# Possible minors are marked `minor`, named and worded as the post says (the report blurs their pictures by setting)
assert by["Tyler"]["minor"] and by["Tyler"]["labels"] == ["mi hijo"] and any(c["words"] for c in by["Tyler"]["cites"])
dump = json.dumps(r)
assert "[name withheld]" not in dump and "Zed" not in dump and "Lena" not in dump and "Dorian Vell" not in by
assert r["notice"].startswith("Associates are named in the subject's own") and all(p["cites"] for p in r["people"])
# AN9: the same person has a different id in another case
assert graph.associates(posts_, cands, subject, case_key="other")["people"][0]["id"] != r["people"][0]["id"] or \
    not set(p["id"] for p in graph.associates(posts_, cands, subject, case_key="other")["people"]) & {p["id"] for p in r["people"]}


def probe(*texts, labels=()):
    """associates() on posts by the subject's own account; returns (result, its JSON)."""
    ps = [{"id": k, "account_url": fb, "url": None, "origin": "fetched", "extra": None, "text": t} for k, t in enumerate(texts)]
    rows = [{"id": k, "media_id": k, "label": lab, "post_id": None} for k, lab in enumerate(labels)]
    out = graph.associates(ps, cands[:1], subject, rows, case_key="vance")
    return out, json.dumps(out)


# A minor's name is shown as written, and the entry is marked minor, however it's written
for texts, labels in ((["my son Leo Vell turned 9", "Dinner with Leo Vell"], ()),                     # probe 1: another entry
                      (["My son Leo and my brother Dan"], ()),                                       # probe 2: Dan's quote
                      (["Gym with Leo Vell, my stepson"], ()),                                       # before the word
                      (["Leo Vell, age 9, won his match"], ()),                                      # an age, no word
                      (["Picnic with Leo Vell (16yo)"], ()), (["Leo Vell is 15 today"], ()),
                      (["Leo Vell's 16th birthday!"], ()), (["Proud of Leo Vell, a 5-year-old champ"], ()),
                      (["my daughter leo is here"], ()),                                              # lower case
                      (["Dad to Leo and Emma"], ()),                                                 # "dad to"
                      (["Beach day with mijo Leo"], ()), (["my little girl Leo"], ()),
                      ([], ["Leo (my son)"]), (["Dinner with Leo Vell"], ["Leo Vell, my boy"])):    # photo labels
    out, js = probe(*texts, labels=labels)
    assert "[name withheld]" not in js and any(p["minor"] for p in out["people"]), (texts, labels, js)
assert not hasattr(graph, "minor_names") and not hasattr(graph, "redact")
out, js = probe("My son Leo and my brother Dan")
assert "Dan" in [p["name"] for p in out["people"] if not p["minor"]] and "Leo" in [p["name"] for p in out["people"] if p["minor"]]
assert not any(p["minor"] for p in probe("my brother Dan is 15 minutes late again")[0]["people"][:1])  # not an age
# AN6: contact details, addresses and health words are withheld from quotes
_, js = probe("Visiting my mom in hospital after her chemo.", "Call my brother Dan at (520) 555-0143 or dan.vell@example.com",
              "My sister lives at 44 Birch Street now, see www.example.com/sis")
for leak in ("hospital", "chemo", "555-0143", "dan.vell@example.com", "44 Birch Street", "www.example.com"):
    assert leak not in js, leak
assert "[detail withheld]" in js

c = Case("people test", "self-check")
graph.label_photo(c, 7, "Dan")
assert [x["label"] for x in graph.photo_labels(c)] == ["Dan"] and c.rows("select action from audit")[-1]["action"] == "person marked in photo"

# Leads: the claim against the evidence (a fictional case). Only evidence after the injury, never what the
# investigator set aside or a hit showing someone else; facts only, no fraud wording.
from hunt import leads  # noqa: E402

details = {"injury_date": "2026-03-01", "limits": "No lifting over 5 kg; no long walks; can't drive far; not working",
           "look_for": ["sport"]}
posts_ = [
    {"id": 1, "posted_at": "2026-02-10T10:00:00", "text": "Leg day at the gym!", "media": [{}], "extra": None},
    {"id": 2, "posted_at": "2026-04-02T12:00:00", "text": "Moving day. Helped my brother move the couch.", "media": [{}], "extra": None},
    {"id": 3, "posted_at": "2026-05-03T09:00:00", "text": "First day at the new job! My coworker Sam Lee is great.", "media": [],
     "extra": {"life_event": "started a new job at Harbor Freight Movers"}},
    {"id": 4, "posted_at": "2026-05-20T09:00:00", "text": "Road trip to Flagstaff", "media": [{}], "extra": None},
    {"id": 5, "posted_at": "2026-05-25T09:00:00", "text": "Long hike with friends", "media": [{}], "extra": None},
    {"id": 6, "posted_at": "2026-06-10T09:00:00", "text": "Lunch with my coworker Ana Ruiz", "media": [], "extra": None},
]
hit = lambda i, post, cat, when, status="new", who="unknown", p=0.8: {
    "id": i, "post_id": post, "media_id": i, "category": cat, "what": cat, "t0": None, "t1": None, "verdict": "likely", "p": p,
    "timing": "after" if when >= "2026-03-01" else "before", "days_after": 0, "status": status, "who": who, "posted_at": when}
hits_ = [hit(10, 2, "lifting", "2026-04-02", status="kept", who="him"), hit(11, 1, "sport", "2026-02-10"),
         hit(12, 4, "driving", "2026-05-20", status="not relevant"), hit(13, 5, "walks", "2026-05-25", who="other")]
recs = [{"site": "Texas TDLR licence", "url": "https://x/1", "found_by": ["licences"], "probability": 0.8, "decision": None,
         "finding_ids": [7], "attrs": {"licence": "Electrician", "issued": "2026-04-15", "expires": "2028-04-15"}},
        {"site": "FMCSA", "url": "https://x/2", "found_by": ["fmcsa"], "probability": 0.9, "decision": None, "finding_ids": [8],
         "attrs": {"operation": "Interstate", "registered": "2019-01-01", "last_update": "2026-06-01"}},
        {"site": "Old licence", "url": "https://x/3", "found_by": ["licences"], "probability": 0.1, "decision": None,
         "finding_ids": [9], "attrs": {"licence": "Plumber", "issued": "2026-05-01"}}]  # a namesake's: not the person
people_ = graph.associates([{**p, "account_url": None, "origin": "added", "url": None} for p in posts_], [], [Seed("name", "Dorian Vell")])["people"]
r = leads.leads(details, posts_, hits_, recs, people_)
assert [(x["key"], x["stated"]) for x in r["restrictions"]] == \
    [("lifting", True), ("walking", True), ("driving", True), ("working", True), ("sport", False)], r["restrictions"]
by = {}
for x in r["leads"]:
    by.setdefault(x["restriction"], []).append(x)
assert {x["kind"] for x in by["lifting"]} == {"scan", "post"} and by["lifting"][0]["confidence"] == 0.8  # kept, confirmed him
assert "“Moving day.” … “Helped my brother move the couch.”" in next(x["shows"] for x in by["lifting"] if x["kind"] == "post")
assert {tuple(x["cites"]) for x in by["working"]} == {("A-7",), ("E-3",), ("A-8",), ("E-6",)}, by["working"]
assert next(x for x in by["working"] if x["cites"] == ["E-6"])["shows"] == \
    "A post on 2026-06-10 (101 days after the injury) says: “Lunch with my coworker Ana Ruiz”"
assert {tuple(x["cites"]) for x in by["driving"]} == {("E-4",), ("A-8",)}  # the driving hit was set aside: not a lead
assert [x["kind"] for x in by["walking"]] == ["post"] and "sport" not in by  # her own caption counts; the hit shows
assert [x["leads"] for x in r["restrictions"]] == [2, 1, 2, 4, 0]               # someone else; the gym post was before
assert all(x["days_after"] > 0 and x["date"] >= "2026-03-01" for x in r["leads"])
assert [x["confidence"] for x in r["leads"]] == sorted((x["confidence"] for x in r["leads"]), reverse=True)
words = " ".join(x["shows"] + x["claim"] for x in r["leads"]).lower()
assert not __import__("re").search(r"fraud|\blie|\blied|fake|false claim|malinger|dishonest|exaggerat", words), words
assert leads.leads({"limits": "no lifting"}, posts_, hits_, recs)["leads"] == []  # no injury date: no leads, a note
tl = leads.timeline(details, posts_, hits_, recs)
assert [e["kind"] for e in tl][:3] == ["record", "post", "injury"] and tl[2]["date"] == "2026-03-01"
assert [e["after_injury"] for e in tl[:2]] == [False, False] and all(e["after_injury"] for e in tl[3:])
assert not any(e["kind"] == "stated" and "gym" in e["what"] for e in tl)  # life events only, not every caption
assert any(e["what"] == "Stated in a post: “started a new job at Harbor Freight Movers”" for e in tl)
assert next(e for e in tl if e["cites"] == ["E-2"])["categories"] == ["lifting"]
# Wording: "A photo posted on …", "A post on …", captions quoted, the scan's description in mid-sentence form
assert by["lifting"][0]["shows"].startswith("A photo posted on 2026-04-02 (32 days after the injury) appears to show lifting")
assert leads._shows("Caption: “Carried the sofa down three flights”") == "has the caption “Carried the sofa down three flights”"
assert [leads._shows(w) for w in ("A person lifting a barbell", "Carrying a box", "CDL truck", "Jane lifting")] == \
    ["appears to show a person lifting a barbell", "appears to show carrying a box", "appears to show CDL truck",
     "appears to show Jane lifting"]
assert leads._media({"t0": None, "media_id": None}) == "A post"
# Published competition results (sources/activity.py): a meet after the injury is a lead against lifting and sport;
# every meet is on the timeline
lifter = {"site": "OpenPowerlifting", "url": "https://www.openpowerlifting.org/u/x", "found_by": ["activity"], "probability": 0.8,
          "decision": None, "finding_ids": [11], "attrs": {"meets": [
              {"date": "2025-10-04", "meet": "Desert Classic", "event": "full power (squat, bench, deadlift)", "total_kg": 400.0, "place": "2"},
              {"date": "2026-04-18", "meet": "Spring Open", "event": "deadlift only", "total_kg": 182.5, "place": "1"}]}}
r2 = leads.leads({**details, "limits": "No lifting over 5 kg", "look_for": ["sport"]}, [], [], [lifter])
assert [(x["restriction"], x["cites"], x["confidence"]) for x in r2["leads"]] == [("lifting", ["A-11"], 0.8), ("sport", ["A-11"], 0.8)]
assert r2["leads"][0]["shows"] == ("OpenPowerlifting: competed in Spring Open (deadlift only), total 182.5 kg, place 1 "
                                   "on 2026-04-18 (48 days after the injury)"), r2["leads"][0]["shows"]
assert [e["after_injury"] for e in leads.timeline(details, [], [], [lifter]) if e["kind"] == "record"] == [False, True]

# Entity resolution (hunt/entity.py; fictional people): accounts tied to one already locked get it as a reason,
# once; a conflicting real name is cut out; namesakes below the floor neither get nor pass; never circular
from hunt import entity, search  # noqa: E402
from hunt.seed import Finding  # noqa: E402

X, Y = "8f0e1c3a5b7d9e2f", "13579bdf02468ace"  # two different profile photos (dHash)
def acct(url, p, reasons=(), tags=(), name=None, seed="vellcraft", **attrs):
    return {"url": url, "site": url.split("//")[1].split(".")[0].title(), "probability": p,
            "verdict": "very likely" if p >= 0.8 else "roughly even chance" if p >= 0.2 else "unlikely", "decision": None,
            "seed": {"kind": "username", "value": seed}, "reasons": list(reasons), "tags": list(tags),
            "attrs": {**({"fullname": name} if name else {}), **attrs}}
subj = [Seed("name", "Dorian Vell"), Seed("username", "vellcraft")]
chess = acct("https://chess.test/vellcraft", 0.95, ["+6.5 name 'Dorian Vell' matches 'Dorian Vell'", "+3.4 username 'vellcraft'"],
             ["name", "username"], "Dorian Vell")
tube = acct("https://tube.test/vellcraft", 0.5, ["+3.2 username 'vellcraft' is rare; capped"], ["username"], "Velvet Forge")
kev = acct("https://gitlab.test/vellcraft", 0.5, ["-3.3 name 'Kevin Vell' conflicts with 'Dorian Vell'", "+3.2 username"],
           ["name", "username"], "Kevin Vell")
dev = acct("https://dev.test/vellcraft", 0.5, ["+3.2 username 'vellcraft'"], ["username"])
pics = acct("https://pics.test/vellcraft", 0.5, ["+3.2 username 'vellcraft'"], ["username"], "Velvet Forge")
low = acct("https://low.test/vellcraft", 0.1, ["+3.2 username"], ["username"])
links = acct("https://links.test/vellcraft", 0.5, ["+3.2 username"], ["username"], links=["https://chess.test/vellcraft"])
faces = {chess["url"]: X, tube["url"]: X, kev["url"]: X, dev["url"]: Y, low["url"]: X}
faces[tube["url"]] = X
tied = entity.corroborate([chess, tube, kev, dev, pics, low, links], {**faces, dev["url"]: Y, tube["url"]: X}, subj)
assert tied[tube["url"]][0][:2] == (entity.BITS["avatar"], "photo") and tied[tube["url"]][0][2] == "same profile photo as the Chess account, another possible account"
assert kev["url"] not in tied, tied  # "Kevin Vell" cut out
# below the floor, but the same picture as a locked account: tied by the photo (rank, 2026-12-05: a Facebook people
# search's 149th namesake whose picture is his Instagram's); nothing else reaches it
assert [r[1] for r in tied[low["url"]]] == ["photo"], tied[low["url"]]
assert tied[links["url"]][0][1] == "link"  # links to the locked account
assert pics["url"] not in tied  # a display name never carries a second hop (Tube is only tied by photo)
assert dev["url"] not in tied  # a different photo: no tie
studio = acct("https://studio.test/vellcraft", 0.9, chess["reasons"], ["name", "username"], "Velvet Forge")
assert entity.corroborate([studio, pics], {}, subj)[pics["url"]] == [(entity.BITS["name"], "name", "the same rare display name as the Studio account, another possible account")]
# not ties: an ID that looks like a phone number, initials, a fragment of a handle, two URLs of one account
tok = lambda i: {"tiktok_id": i, "sec_uid": f"MS4wLj{i}", "avatar": f"https://cdn.test/{i}~tplv.jpeg?x=5550104477"}
assert dev["url"] not in entity.corroborate([{**chess, "attrs": {**chess["attrs"], **tok("6812345550104477901")}},
                                             {**dev, "attrs": tok("7205550104477123")}], {}, subj)  # IDs share a 10-digit run
assert not match.phones(tok("6812345550104477901")) and match.phones({"bio": "call (202) 555-0143"}) == {"2025550143"}
phone = {"phone": "+1 (555) 010-4477"}
assert entity.corroborate([{**chess, "attrs": phone}, {**dev, "attrs": phone}], {}, subj)[dev["url"]][0][1] == "phone"
for shown in (("DVC", "D V C"), ("Vellcraft Studio", "Vellcraft Studio"), ("VELLCRAFT", "Vell Craft")):
    assert not entity.corroborate([{**studio, "attrs": {"fullname": shown[0]}}, {**pics, "attrs": {"fullname": shown[1]}}], {}, subj)
again = acct("https://chess.test/vellcraft?lang=en", 0.5, ["+3.2 username"], ["username"], links=[chess["url"]])
assert again["url"] not in entity.corroborate([chess, again], {}, subj)
# a seed taken from the receiving account never lets the giver vouch for it
chess2 = {**chess, "reasons": chess["reasons"] + ["+4.0 username 'velvetforge' is one the subject uses"]}
assert tube["url"] not in entity.corroborate([chess2, tube], {chess["url"]: X, tube["url"]: X}, subj, {"velvetforge": tube["url"]})
# the subject's own name or handle is never a "rare display name" tie (already counted; namesakes share it)
twin = acct("https://twin.test/vellcraft", 0.5, ["+3.2 username"], ["username"], "Dorian Vell")
assert twin["url"] not in entity.corroborate([chess, twin], {}, subj)
# End to end through search.build: the stored photos tie an account to a locked one, which locks it
ec = Case("entity test", "self-check, fictional")
ec.add_seeds(subj)
ec.add_run("maigret", subj[1], "found", 3, 600, "")
for site, attrs in (("Chess", {"fullname": "Dorian Vell", "image": "https://img.test/a.png"}), ("Tube", {"image": "https://img.test/b.png"}),
                    ("Lab", {"fullname": "Kevin Vell", "image": "https://img.test/c.png"})):
    ec.add_finding(Finding("maigret", subj[1], site, f"https://{site.lower()}.test/vellcraft", attrs))
for img in ("a", "b", "c"):
    ec.add_avatar(f"https://img.test/{img}.png", img.encode(), X)
built = {c["site"]: c for c in search.build(ec)["candidates"]}
assert built["Chess"]["probability"] > 0.9 and built["Tube"]["probability"] > 0.9, built["Tube"]["reasons"]
assert any("same profile photo as the Chess account" in r for r in built["Tube"]["reasons"])
assert built["Lab"]["probability"] < 0.2 and not any("same profile photo" in r for r in built["Lab"]["reasons"])
# Name rules: a different first name with the same surname conflicts; a form of the surname beside a word counts
assert match.compare_names("Kevin Vell", "Dorian Vell")[0] < 0 and match.compare_names("John Smith", "Robert Smith")[0] < 0
assert match.compare_names("Bob Smith", "Robert Smith")[0] > 0 and match.compare_names("Robert James Smith", "Robert Smith")[0] > 0
# A bio's stated age or birth year against the subject's
from datetime import date  # noqa: E402

bio = lambda b: [r for r in match.score(subj[1], "https://x.test/vellcraft", {"bio": b}, subj + [Seed("dob", "1990-05-05")])[2] if "bio" in r]
assert bio(f"Dad, {date.today().year - 1990} y/o")[0].startswith("+4.2") and bio("born 1962")[0].startswith("-3.2") and bio("hello") == []

print("ok")

# Place weight: u is the state's share of the people, and a place beside a common handle or the searched name is
# never the second identifier (fictional people)
from hunt.geo import Place, share  # noqa: E402
FL = Place("Florida", 27.76, -81.69, "us", "US-FL", 8, "Florida, United States", 900)
WY = Place("Wyoming", 43.00, -107.55, "us", "US-WY", 8, "Wyoming, United States", 700)
assert abs(share(FL) - 0.065) < 0.002 and abs(share(WY) - 0.0017) < 0.0002 and share(Place("Leeds", 53.8, -1.5, "gb", "GB-ENG", 16, "Leeds")) is None
here = lambda where: dict(places={where.text: where, f"{where.text}, home": where}, attrs={"location": where.text})
def placed(seed, where, taken=None):
    pl = here(where)
    return match.score(seed, "https://tube.test/x", pl["attrs"], [Seed("name", "Dorian Vell"), seed, Seed("location", f"{where.text}, home")],
                       taken=taken, places=pl["places"])
rare, common = Seed("username", "velvetforge"), Seed("username", "dorian")
p_fl, _, why_fl, _ = placed(rare, FL, {"velvetforge": (40, 700)})
p_wy, _, why_wy, _ = placed(rare, WY, {"velvetforge": (40, 700)})
assert p_fl >= 0.55 and p_wy > p_fl, (p_fl, p_wy, why_fl)  # a fairly distinctive handle plus a state lifts; a small state more
p_co, _, why_co, _ = placed(common, FL, {"dorian": (400, 700)})
assert p_co <= 0.5 and any("place beside a common name or handle" in r for r in why_co), why_co
p_nm, _, why_nm, _ = placed(Seed("name", "Dorian Vell"), WY)
assert p_nm <= 0.5 and any("capped" in r for r in why_nm), why_nm  # a namesake in the same small state stays out

# The area prior: about how many share the name in the US; a name-search profile with nothing else starts at 1 in that many
assert 2000 < match.namesakes("Tyler Smith") < 8000 and match.namesakes("James Smith") > 20000, match.namesakes("Tyler Smith")
assert match.namesakes("Dorian Vell") == 0 and match.namesakes("Smith") == 0
assert match.namesakes("Jim Gray") == match.namesakes("James Gray") > 2000  # a nickname is its full name
tyler = Seed("name", "Tyler Smith")
assert match.score(tyler, "https://facebook.com/x", {"fullname": "Tyler Smith"}, [tyler],
                   crowd=match.namesakes("Tyler Smith"))[0] < 0.01
print("area prior: ok")

# Ties from one other page count once, at the strongest; two pages are two ties; the account's own page isn't grouped
page = "https://instagram.com/aunt_example"
one = [{"type": "circle", "url": page, "quote": "follows"}, {"type": "relative", "url": page, "quote": "tags"}]
two = [{"type": "circle", "url": page, "quote": "follows"}, {"type": "relative", "url": "https://facebook.com/cousin.x", "quote": "tags"}]
s1 = match.score(rare, "https://example.com/xq7dorianv", {"clues": one}, subject)
s2 = match.score(rare, "https://example.com/xq7dorianv", {"clues": two}, subject)
assert s1[0] < s2[0] and any("counted once" in r for r in s1[2]), s1[2]
assert any(r.startswith(f"+{match.CLUE_BITS['relative']:.1f}") and "tags" in r for r in s1[2]), s1[2]  # the stronger kept
print("one page, one tie: ok")

# A seed the detective took from a record that fits by place only ("lead:" source) finds leads, never her accounts
mail = Seed("email", "jq.vell@example.com")
subj = [Seed("name", "Dorian Vell"), mail]
lead_src = {"jq.vell@example.com": "lead:https://licenseesearch.fldfs.com/BulkDownload#W1"}
p_lead, _, why_lead, _ = match.score(mail, "https://example.com/u/jq", {}, subj, derived=lead_src)
p_hers, *_ = match.score(mail, "https://example.com/u/jq", {}, subj, derived={"jq.vell@example.com": "https://voter.test#FL-1"})
assert p_lead < 0.4 < p_hers and "a lead, not hers until confirmed" in why_lead[0], (p_lead, p_hers, why_lead)
listed, *_ = match.score(Seed("name", "Dorian Vell"), "https://example.com/u/x", {"bio": "mail jq.vell@example.com"}, subj,
                         derived=lead_src)
assert listed < 0.4, listed
typed, *_ = match.score(mail, "https://example.com/u/jq", {}, subj)  # an email she typed: no derived source at all
assert typed > 0.9 > 0.4 > p_lead, (typed, p_lead)
print("lead seeds: ok")

# The typed handle: with the profile's name read it is near certain; read as nothing (a blocked page), it stays at the
# lone-identifier cap, which is also what keeps a stranger's same handle on another site out of the likely set
h = Seed("username", "kq7vellum")
subj = [Seed("name", "Dorian Vell"), Seed("location", "Orlando, FL"), h]
read, *_ = match.score(h, "https://www.tiktok.com/@kq7vellum", {"fullname": "Dorian Vell"}, subj)
blank, *_ = match.score(h, "https://www.tiktok.com/@kq7vellum", {}, subj)
assert read > 0.95 and abs(blank - 0.35) < 0.01, (read, blank)
print("typed handle: ok")

# A page the reader couldn't get (insite's read: "blocked") is unread, not blank; a later good read wins over the marker
p_unread, _, why_unread, _ = match.score(h, "https://www.tiktok.com/@kq7vellum", {"read": "blocked"}, subj)
assert any("couldn't read the page (blocked)" in r for r in why_unread), why_unread
p_later, _, why_later, _ = match.score(h, "https://www.tiktok.com/@kq7vellum", {"read": "blocked", "fullname": "Dorian Vell"}, subj)
assert p_later > 0.95 and not any("couldn't read" in r for r in why_later), why_later
print("unread pages: ok")
