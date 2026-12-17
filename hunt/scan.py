"""Scan a subject's posts, photos and videos for what the case asks about. The machine only surfaces; the
investigator decides.

Order: posts after the injury date first (those whose caption already matches before the rest, photos and cover
thumbnails before videos), then the before-injury baseline. Passes, one model in memory at a time:
  1. text: keyword lists over captions and the comments she could see, and a post's own tags. A caption that
     matches is read by the model before it is listed: does it say the writer did it, or is it an advert?
  2. the index (hunt/reel.py): every photo and video keyframe becomes one embedding, saved beside case.db as it
     goes, so nothing is decoded or embedded twice and a crash resumes
  3. the head (a small classifier on those embeddings; a typed item is matched by its words) picks the candidate
     photos and stretches of video
  4. the describer, vlm.describe(), looks at each candidate once, SLOTS at a time: one neutral sentence of what is
     visibly happening, and yes / no / unclear per category
  5. faces on the hits' pictures (hunt/face.py): the boxes of children's faces, so a report can pixelate just those,
     and, when the case has a reference photo or a confirmed account's profile photo, whether it is the subject (hits.who)
The first FIRST items go through 2-5 before the rest, so the first footage hits show within a minute.
Hits never claim more than "likely". Originals are always kept untouched.

Tables, created here on first use:
  hits(id, post_id, media_id, category, what, t0, t1, verdict, p, timing, days_after, status, who, file, blur, created)
       blur: a child's face was found in the picture (the boxes are in hit_extra)
  hit_extra(hit_id, extra): JSON {children: [[x, y, w, h] as fractions], faces, text: [readable signs and plates],
       throwback: why it may be an old picture, head: the classifier's score}
  scanned(media_id, category): photos and videos already checked for a category, so a rescan only looks at new posts
"""

import asyncio
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

from . import closer, keep, photo, posts, reel, similar, sound, vlm
from .match import verdict
from .seed import now

CLIP_MODEL = "openai/clip-vit-large-patch14"  # same-picture and face checks (similar.py, face.py); hunt setup fetches it
GPU = asyncio.Lock()  # one scan at a time on the graphics card; searches and exports don't wait on it
REVIEWING = set()  # cases with a collect-and-review job running (api2/quickscan.py): the describer stays loaded for all of it, so
#                    anything that would make the model server swap it out for another model should wait while this is not empty
FIRST = 120  # photos and videos indexed and described before the rest: first hits in under a minute
SLOTS = 8  # describer calls at once per describer server (vlm.width()): three helpers, three times as many in flight
ABOUT = "about_case"  # the category of a post where they talk about their accident, injury or claim, said or written
DESCRIBE_MAX = 400  # candidates described in one run, best first; the rest are listed undescribed
MERGE_S = reel.MERGE_S  # candidate frames this close in time form one stretch
OCR_TIMEOUT = 30  # seconds for one screenshot's text
MAX_STRETCHES = 3  # describer calls per video at most, best first: a post's strongest moments
SEEN_ON_A_PERSON = {"lifting", "sport", "other_job"}  # categories only a person in the picture can show
SAME = 0.97  # cosine of two pictures' embeddings at which they are the same picture (a repost)
THROWBACK = re.compile(r"#?\btbt\b|throw ?back|flash ?back|#fbf\b|\b\d+ (?:years?|yrs?|months?) ago\b|\byears ago\b|"
                       r"\bback (?:in|when)\b|\bon this day\b|\bmemor(?:y|ies)\b|\bold (?:photo|pic|picture|video)\b|"
                       r"#latergram|\bhace \d+ años\b|\brecuerdos?\b", re.I)
STATUSES = ("new", "kept", "not relevant", "in report")
# ponytail: hand-set probabilities. Calibrate from the investigator's keep / not-relevant labels.
P_YES_MANY, P_YES_ONCE, P_UNCLEAR, P_TEXT = 0.7, 0.5, 0.3, 0.5
P_CAP = 0.79  # the machine never says more than "likely"
SURE = 0.9  # a classifier score at which one photo counts like several frames

# Words of the claim's own details from her restrictions text (the injury, a body part, the work, an activity): a word
# like "hurt" or "claim" alone is not enough, it must name something of this case (lead, 2026-12-04: an export called
# the owner's videos "about the injury"). No restrictions typed: nothing is filed under ABOUT. Common words never count.
CLAIM_STOP = set("""with without from than more less over under only must should avoid avoiding restricted restriction restrictions
limit limits limited pounds lbs hours hour days weeks week months light duty full time per each that this they their them
there have been being also above below while after before until able unable which when where what other others some
none none client claimant subject patient states stated says said note notes than then into onto upon about around""".split())


def claim_terms(limits: str) -> list[str]:
    """The claim's own words from her restrictions text, as stems ("shoulder", "lift" from "lifting"): what spoken or
    written words must name for a post to count as about this case."""
    words = re.findall(r"[a-záéíóúñü]{4,}", (limits or "").lower())
    return list(dict.fromkeys(w[:max(4, len(w) - 3)] for w in words if w not in CLAIM_STOP))


def _names_claim(text: str, state) -> bool:
    terms = state.get("claim") or []
    return any(re.search(rf"\b{re.escape(t)}", text or "", re.I) for t in terms)


# Their own words about what happened to them: the most useful thing there is. Words, never pictures, and always
# looked for; kept apart from CATEGORIES, which other screens map one for one onto their own checks.
WORDS = {
    ABOUT: {
        "label": "words that name the claim's details",
        "prompts": [],
        "keywords": [
            r"accidents?", r"crash\w*", r"wreck\w*", r"collision", r"rear[- ]ended", r"injur\w*", r"hurts?", r"hurting", r"pains?", r"painful",
            r"surger\w+", r"surgeon\w*", r"hospital\w*", r"emergency room", r"doctor\w*", r"physical therap\w+", r"physio\w*",
            r"therap(?:y|ist)\w*", r"chiropract\w*", r"mri", r"x-?rays?", r"concussion\w*", r"whiplash", r"fractur\w*",
            r"herniat\w*", r"sprain\w*", r"recover\w*", r"rehab\w*", r"diagnos\w*", r"medication\w*", r"painkiller\w*",
            r"crutch\w*", r"wheelchair", r"brace", r"cast", r"sling", r"lawsuit\w*", r"lawyer\w*", r"attorney\w*", r"su(?:e|ed|ing)",
            r"settlement\w*", r"claim\w*", r"insurance", r"compensation", r"workers'? comp\w*", r"disabilit\w+", r"disabled",
            r"out of work", r"can'?t work", r"able to work", r"fell",
            # Spanish: many claimants post in it
            r"accidente\w*", r"choque\w*", r"choc[oó]", r"chocar\w*", r"chocaron", r"lesi[oó]n\w*", r"lesionad\w+", r"herid\w+", r"dolor\w*", r"duele\w*",
            r"cirug[ií]a\w*", r"operaci[oó]n\w*", r"operaron", r"emergencias?", r"m[eé]dic\w+", r"terapia\w*", r"fisioterap\w+",
            r"quiropr[aá]ctic\w+", r"radiograf[ií]a\w*", r"resonancia", r"quebr\w+", r"hernia\w*", r"esguince\w*", r"recuper\w+",
            r"rehabilitaci[oó]n", r"diagn[oó]stic\w+", r"medicamento\w*", r"muletas?", r"silla de ruedas", r"yeso", r"f[eé]rula",
            r"demanda\w*", r"abogad\w+", r"reclam\w+", r"aseguradora\w*", r"el seguro", r"indemnizaci[oó]n\w*", r"compensaci[oó]n",
            r"incapacidad", r"discapacidad", r"no puedo trabajar", r"me ca[ií]", r"ca[ií]da"],
        "question": "? In these words, is the writer telling of their own real accident, injury, pain, medical treatment or "
                    "recovery, or of a legal or insurance claim of their own? Answer \"no\" for a figure of speech (\"sue me\", "
                    "\"I'm a wreck\", \"that killed me\"), for a thing rather than their body (surgery on a computer, a drive's "
                    "recovery, a product that helps with pain, a crash in a game) and for someone else's.",
    },
}
CATEGORIES = {  # key -> {label, prompts (CLIP), keywords (regex stems over text), question (vision model)}
    "activity": {
        "label": "physical activity",
        "prompts": ["a photo of a person doing hard physical work", "a photo of a person digging or gardening",
                    "a photo of a person climbing", "a photo of a person moving furniture",
                    "a photo of a person doing strenuous exercise"],
        "keywords": [r"work(?:ed|ing)? ?out", r"exercis\w*", r"climb\w*", r"dig(?:ging)?", r"garden\w*", r"danc\w*",
                     r"yoga", r"kayak\w*", r"surf\w*", r"ski(?:ing|ed)?", r"cycl\w*", r"bike ride", r"mov(?:ed|ing) house",
                     r"diy", r"renovat\w*", r"mow\w*"],
        "question": "a person doing physical work or exertion that is not a sport and not plain walking: digging, gardening, "
                    "mowing, shovelling, chopping wood, climbing a ladder, moving furniture, painting a wall, mopping, "
                    "paddling a kayak or canoe, dancing, yoga",
    },
    "lifting": {
        "label": "lifting or carrying",
        "prompts": ["a photo of a person lifting a heavy object", "a photo of a person carrying a box",
                    "a photo of a person carrying something heavy", "a photo of a person lifting weights",
                    "a photo of a person holding a heavy bag"],
        "keywords": [r"lift\w*", r"carr(?:y|ies|ied|ying)", r"deadlift\w*", r"squat\w*", r"bench(?:ed)? press",
                     r"heavy", r"\d+ ?(?:kg|kgs|lbs?|pounds)", r"hauling", r"boxes", r"furniture"],
        "question": "a person lifting or carrying something heavy or bulky (a box, furniture, a sack, a loaded barbell, "
                    "a child); a handbag, a phone or a cup doesn't count",
    },
    "sport": {
        "label": "sport and gym",
        "prompts": ["a photo of a person playing sport", "a photo of a person exercising in a gym",
                    "a photo of a person running a race", "a photo of a person cycling", "a photo of a person swimming"],
        "keywords": [r"gym", r"football", r"soccer", r"rugby", r"tennis", r"golf", r"basketball", r"cricket",
                     r"training", r"crossfit", r"marathon", r"parkrun", r"\d+ ?k run", r"personal best", r"\bpb\b",
                     r"match", r"tournament", r"swim\w*", r"running"],
        "question": "a person playing a sport or exercising (a match, a race, running, cycling, swimming, a gym workout, "
                    "weightlifting, climbing)",
    },
    "walks": {
        "label": "long walks or hikes",
        "prompts": ["a photo of a person hiking on a trail", "a photo of a person walking in the countryside",
                    "a photo of a person with a backpack on a mountain hike", "a photo of a hiking trail in the mountains"],
        "keywords": [r"hik\w*", r"trek\w*", r"walk(?:ed|ing)?", r"trail", r"summit\w*", r"ramble\w*", r"\d+ ?(?:km|miles)",
                     r"steps", r"camino"],
        "question": "a long walk or hike: a person walking on a trail, in hills or countryside, or the walker's own view "
                    "of the path",
    },
    "travel": {
        "label": "travel",
        # Broadened on the dev split: train platforms, ski slopes and cruise ships were missed at this gate.
        "prompts": ["a photo of an airport terminal or an airplane cabin", "a photo of a train station platform with a train",
                    "a photo of tourists sightseeing at a famous landmark", "a photo of a beach resort or a ski resort on holiday",
                    "a photo of a cruise ship or a cable car"],
        "keywords": [r"holiday", r"vacation", r"trip", r"flight", r"airport", r"abroad", r"hotel", r"road ?trip",
                     r"travel\w*", r"getaway", r"cruise"],
        "question": "travel or a holiday away from home: an airport, a plane, a train journey, luggage, a cruise ship, a "
                    "hotel, a ski or beach resort, tourists at a famous sight; a local park, river, lake or hill is not travel",
    },
    "other_job": {
        "label": "working another job",
        "prompts": ["a photo of a person working at a job", "a photo of a person using power tools",
                    "a photo of a construction worker", "a photo of a person serving customers",
                    "a photo of a person in a work uniform"],
        "keywords": [r"shift", r"new job", r"my business", r"clients?", r"customers?", r"invoice\w*", r"side hustle",
                     r"gig", r"hiring", r"deliver(?:y|ies|ing)", r"contract(?:or)?", r"overtime", r"booked"],
        "question": "a person doing a job: building, repairing, using power tools, driving a work vehicle, serving "
                    "customers, cooking in a restaurant, cutting hair; a sports kit or someone speaking at an event is not work",
    },
    "driving": {
        "label": "driving",
        "prompts": ["a photo of a person driving a car", "a photo taken from the driver's seat of a car",
                    "a photo of a person behind a steering wheel", "a photo of a person driving a truck"],
        "keywords": [r"driv(?:e|es|ing|en)", r"drove", r"behind the wheel", r"road ?trip", r"commut\w*"],
        "question": "a person driving a vehicle",
    },
    "injury": {
        "label": "mentions of the injury",
        "prompts": ["a photo of a person with a cast or a brace", "a photo of a hospital room",
                    "a photo of a person in physiotherapy", "a photo of a bandaged injury",
                    "a photo of a person on crutches"],
        "keywords": [r"injur\w*", r"back pain", r"physio\w*", r"surgery", r"hospital", r"accident", r"recover\w*",
                     r"sick note", r"claim", r"compensation", r"crutch\w*", r"brace", r"\bcast\b", r"x-?ray"],
        "question": "an injury or its treatment: a cast, a brace, crutches, a sling, a bandage, a wheelchair or walking "
                    "frame, a hospital bed, physiotherapy",
    },
}
NEGATIVES = ["a photo of food", "a photo of a pet", "a photo of a person sitting and relaxing",
             "a close-up portrait of a person's face", "a photo of a room interior", "a screenshot of text",
             "a photo of a document", "a group of people posing for a photo"]

# Hits join posts and media, so their tables come first: a case with no posts yet must still list (no) hits.
SCHEMA = posts.SCHEMA + posts.EXTRA + """
create table if not exists hits (id integer primary key, post_id int, media_id int, category text, what text,
    t0 real, t1 real, verdict text, p real, timing text, days_after int, status text default 'new',
    who text default 'unknown', file text, blur int default 0, created text,
    unique (post_id, media_id, category, t0));
create unique index if not exists hits_once on hits (post_id, coalesce(media_id, 0), category, coalesce(t0, -1));
create table if not exists hit_extra (hit_id integer primary key, extra text);
create table if not exists scanned (media_id int, category text, primary key (media_id, category));
create table if not exists captions_read (post_id int, category text, said text, primary key (post_id, category));
create table if not exists clip_cache (key text primary key, emb blob);
"""


async def run(case, look_for: list[str], limits: str, injury_date: str | None, emit, pause: asyncio.Event,
              check_everything: bool = False, clear_faces: bool = True, embedder=None, keep: bool = False,
              speech: bool = True, sweep: bool = True, look: int = 0) -> None:
    """Scan every collected post for the categories and custom items in look_for, emitting
    `scan` progress and a `hit` per finding. Waits on `pause` between items. check_everything: the describer
    looks at every photo and every stretch of video, not only the classifier's candidates. clear_faces: also
    list the pictures that show the account's main face best (FACE); off for a pass made while still collecting.
    embedder: a picture model the caller already loaded (reel.Embedder), used and left loaded. keep: the describer
    stays loaded when the pass ends, for the next pass of one long review (the last pass frees it). speech: off
    when the caller listens to the videos itself, beside this pass (words()).
    A post held only as a cover (no video is saved): its cover is ranked with the pictures, then the closer.LOOK
    posts that rank highest have their video opened (closer.py: fetched, read, described, deleted). Every other
    post is judged by its cover alone: a cover the picture search picked is described as a
    picture. `sweep` (the default since the owner, 2026-12-04: "it shouldnt be descibing just the cover. it should understand
    the audio of what was said, what happened within it") opens the rest too, in the same order; sweep=False is the
    old covers-first review. `look`: open only that many of the best posts' videos and leave the rest unscanned for the
    next pass (the quick scan's first look at a profile's first page, while the rest is still listed)."""
    if case.meta("media_since"):  # a MediaPuller case is never reviewed or described, whatever starts the job
        return
    case.db.executescript(SCHEMA)
    emit({"type": "stage", "stage": "scanning"})
    cats = categories(wanted(case, look_for))
    todo = order([p for p in posts.list_posts(case) if not (p.get("extra") or {}).get("not_subject")], injury_date)
    seen = {(r["media_id"], r["category"]) for r in case.rows("select media_id, category from scanned")}
    media = triage([(p, m) for p in todo for m in p["media"]
                    if check_everything or any((m["id"], c) not in seen for c in cats)], cats, injury_date)
    progress = _Progress(emit, todo, media)
    case.audit("scan started", {"look_for": look_for, "injury_date": injury_date, "posts": len(todo),
                                "media": len(media), "check_everything": check_everything})

    # 1. Text: captions (read by the model before they are listed), the comments she could see, the post's own tags
    read = {(r["post_id"], r["category"]) for r in case.rows("select post_id, category from captions_read")}
    claims = []  # (post, its first picture, {category: the matching words}, [(category, a comment's or tag's reason)])
    for p in todo:
        await pause.wait()
        first = p["media"][0]["file"] if p["media"] else None
        matched = {c: found for c, spec in cats.items() if (p["id"], c) not in read and (found := _keywords(p["text"], spec))}
        other = [(c, f"Comment by {com['author'] or com['handle']}: “{found}”") for c, spec in cats.items() if c != ABOUT  # theirs, not a commenter's
                 for com in p.get("visible_comments") or [] if (found := _keywords(com["text"], spec))] + _tags(p, cats)
        for c, why in other:  # one hit per post and category: a caption that says it wins, so those wait for its reading
            if c not in matched:
                progress.found += _hit(case, emit, p, None, c, why, None, None, P_TEXT, injury_date, first)
        if matched:
            claims.append((p, first, matched, [(c, why) for c, why in other if c in matched]))
        if not p["media"]:
            progress.done(1)

    covered = any(m["kind"] == "cover" for _, m in media)
    state = {"unavailable": None, "waiting": set(), "keep": keep, "speech": speech, "hold": covered, "reloads": 0, "reload_s": 0.0,
             "claim": claim_terms(limits)}
    if media:
        async with GPU:
            index = await asyncio.to_thread(reel.Index, case)
            # covers are ranked all at once (seconds for hundreds); saved videos in two parts, so the first hits come early
            parts = [media[:FIRST], media[FIRST:]] if len(media) > 1.5 * FIRST and not covered else [media]
            own = waking = None
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    if covered:
                        await _card_free(emit)
                        waking = asyncio.ensure_future(wake(emit))  # the describer loads now, not at its first picture
                    if covered and embedder is None:  # one picture model for the covers and every video opened after them
                        own = embedder = await asyncio.to_thread(reel.Embedder, index.model)
                    for part in parts:
                        seen_in = {c: spec for c, spec in cats.items() if spec["prompts"]}  # ABOUT is words only
                        await _index(case, part, index, seen_in, pause, progress, emit, embedder)
                        jobs = plan(case, index, part, seen_in, seen, check_everything, injury_date)
                        covers = [(p, m) for p, m in part if m["kind"] == "cover"]
                        said = {p["id"] for p, *_ in claims}
                        first = [j for j in jobs if j["media"]["kind"] != "cover"]  # photos: described as they are
                        progress.planned(first, [pm for pm in part if pm[1]["kind"] != "cover"])
                        await _said(case, claims, cats, injury_date, emit, progress, state)
                        # the photos, and beside them the videos opened best first: neither waits for the other
                        await asyncio.gather(
                            _describe(case, part, first, cats, limits, injury_date, emit, pause, progress, Path(tmp), state),
                            _closer(case, covers, jobs, said, cats, seen_in, seen, check_everything, limits, injury_date, emit,
                                    pause, progress, Path(tmp), state, index.model, embedder, sweep, look) if covers else asyncio.sleep(0))
                        waiting = {j["media"]["id"] for j in jobs[DESCRIBE_MAX:]} | state["waiting"]
                        if waiting and not look:  # a first look leaves the rest to the next pass by design
                            emit({"type": "log", "message": f"{len(waiting)} photos and videos are still waiting to be "
                                                            "described or listened to: scan again to carry on"})
                        if state["unavailable"] is None:  # unchecked media are looked at again next time
                            case.db.executemany("insert or ignore into scanned values (?, ?)",
                                                [(m["id"], c) for _, m in part for c in cats if m["id"] not in waiting])
                finally:
                    if waking:
                        waking.cancel()
                    if own:
                        own.close()
                    if not keep:
                        await vlm.unload()
    if claims:  # nothing to look at: the captions still get read
        await _said(case, claims, cats, injury_date, emit, progress, state)
        if not keep:
            await vlm.unload()
    if clear_faces:
        progress.found += await _clear_faces(case, injury_date, emit)
    await _faces(case, emit)  # caption and tag hits too: their picture may show a child
    # the sounds of the posts with a moment to show: the collector reads a sound's page beside the comments, so a
    # pass made while it was still collecting may have read a sound from its name alone
    shown = {r["post_id"] for r in case.rows("select distinct post_id from hits")}
    unread = [p for p in todo if p["id"] in shown and (s := sound.of(p)) and not s.get("original") and sound.read(s) is None]
    if unread and state["unavailable"] is None:
        await sound.fill(unread)
        if not keep:
            await vlm.unload()
    progress.finish()
    if state["unavailable"] and (left := case.rows("select count(*) as n from hits where what like '%not yet described'")[0]["n"]):
        # said where she sees it (a toast), not only in the log: last night 17 of 18 picks stayed undescribed, "0 errors"
        emit({"type": "notice", "at": time.time(), "message": f"The picture describer couldn't be reached, so {left} "
              f"moment{'s' * (left != 1)} {'are' if left != 1 else 'is'} listed as picked but not yet described. Scan again "
              "once it is back to describe them."})
    if state["reloads"]:  # so a slow run says why
        emit({"type": "log", "message": f"Describer: {state['reloads']} reload{'s' * (state['reloads'] != 1)}, +{state['reload_s']:.0f} s "
                                        "(another program had the model server swap it out)"})
    case.audit("scan finished", {"hits": progress.found, "vision_model": state["unavailable"] or "ok",
                                 "describer_reloads": state["reloads"], "reload_s": round(state["reload_s"], 1)})


async def _closer(case, covers, jobs, said, cats, seen_in, seen, check_everything, limits, injury_date, emit, pause, progress,
                  tmp: Path, state, model, embedder, sweep, look=0):
    """The posts held only as a cover, opened best first (closer.ranked): each video is fetched to `tmp`, its frames
    read, its moments planned and described like a saved video's, a frame kept for each hit, and the file deleted.
    What is said in it is heard while it is here. Only the first closer.LOOK get this; with `sweep` the rest follow,
    closer.WAVE at a time. A post that isn't opened, or whose video can't be had, is described from its cover, if the
    picture search picked it."""
    cover_job = {j["media"]["id"]: j for j in jobs if j["media"]["kind"] == "cover"}
    left = list(covers)
    top = min(look or closer.LOOK, len(left))
    sweep = sweep and not look  # look: open only the best `look` now; the rest wait, unscanned, for the next pass
    first = min(closer.FIRST, top)  # a tiny first batch: its 3 videos land in ~4 s, not 9 sharing the slots with the next two
    sizes = [first] * bool(first) + [min(closer.FETCHERS, top - i) for i in range(first, top, closer.FETCHERS)] + \
        ([closer.WAVE] * -(-(len(left) - top) // closer.WAVE) if sweep else [])  # small first, so the best posts' detail lands early
    voice = {p["id"] for p, _ in covers if sound.original(p)}
    sounds = asyncio.ensure_future(sound.fill([p for p, _ in covers]))  # what the reused sounds are used for, read beside the batches

    def take(n):  # the next posts to open, by what is known now: a sound read since the last batch counts
        nonlocal left
        order = closer.ranked(left, jobs, said, {p["id"] for p, _ in left if sound.matters(p)}, voice)
        left = order[n:]
        return order[:n]
    read = lambda n, wave: asyncio.ensure_future(closer.read(case, wave, embedder, model, tmp / f"look{n}"))  # noqa: E731
    queued, waves = [], iter(enumerate(sizes))  # batches being fetched and read: closer.AHEAD ahead of the one being described

    def queue():
        for n, size in waves:
            if wave := take(size):
                queued.append((wave, read(n, wave)))
            return
    hearing = []  # each batch's speech, heard on its own track
    for _ in range(closer.AHEAD):  # several: a batch's slowest video no longer holds the line (2026-12-05)
        queue()
    try:
        while queued:
            await pause.wait()
            now, coming = queued.pop(0)
            scratch, videos = await coming
            queue()  # the line never idles: while this one is described, the next ones are on their way
            heard = None
            try:
                # a batch none of whose videos could be had (a block, dead links) has nothing to plan: its covers stand in
                found = plan(case, scratch, videos, seen_in, seen, check_everything, injury_date) if videos else []
                had = {m["id"] for _, m in videos}
                found += [cover_job[m["id"]] for _, m in now if m["id"] not in had and m["id"] in cover_job]
                progress.planned(found, now)
                # what is said in them is heard beside the next batches (whisper is the slowest step): the pictures
                # never wait for it, and the files stay until they are heard
                heard = asyncio.ensure_future(_spoken(case, videos, cats, injury_date, emit, progress, state, True))
                await _describe(case, [], found, cats, limits, injury_date, emit, pause, progress, tmp, state)
            finally:
                if heard is None:
                    closer.forget(videos)
                else:
                    heard.add_done_callback(lambda _, v=videos: closer.forget(v))
                    hearing.append(heard)
        await asyncio.gather(*hearing)
    finally:
        for _, coming in queued:  # stopped early: nothing fetched is left behind
            coming.cancel()
        for h in hearing:
            h.cancel()
        sounds.cancel()  # the sounds not read by now wait for a later scan...
    if look:  # the first page's first look (api2/quickscan): what wasn't opened is left for the full pass
        state["waiting"] |= {m["id"] for _, m in left}
        return
    hit = {r["post_id"] for r in case.rows("select distinct post_id from hits")}
    await sound.fill([p for p, _ in covers if p["id"] in hit])  # ...except those of the posts with a moment to show
    alone = left  # not opened: judged by the cover alone, described when the picture search picked it
    by_cover = [cover_job[m["id"]] for _, m in alone if m["id"] in cover_job]
    progress.planned(by_cover, alone)
    # ...while the line is free again: the next posts that may carry their own voice (their own sound, or a sound the
    # collector didn't name) are listened to, for their own words about the case; someone else's music is skipped
    ears = asyncio.ensure_future(_listen(case, [pm for pm in alone if pm[0]["id"] in voice or not sound.of(pm[0])][:closer.LISTEN],
                                         cats, injury_date,
                                         emit, progress, state, tmp))
    try:
        await _describe(case, [], by_cover, cats, limits, injury_date, emit, pause, progress, tmp, state)
        await ears
    finally:
        ears.cancel()


async def _listen(case, picks, cats, injury_date, emit, progress, state, tmp: Path):
    """Hear what is said in these posts without opening their pictures: the sound alone where the platform gives it
    apart, else the file, transcribed (words()) and deleted. A moment found keeps the cover as its picture."""
    if not picks or not vlm.WHISPER_HOST:
        return
    slots = asyncio.Semaphore(closer.FETCHERS)

    async def one(p, m):
        folder = tmp / f"hear{m['id']}"
        async with slots:
            try:
                if file := await closer.fetch(p, folder, audio=True):
                    progress.found += await words(case, p, m | {"kind": "video", "file": str(file), "still": m["file"]},
                                                  cats, injury_date, emit, state)
            except Exception:  # noqa: BLE001  a wall or a dead link: this post keeps its cover
                pass
            finally:
                shutil.rmtree(folder, ignore_errors=True)
    await asyncio.gather(*(one(p, m) for p, m in picks))


def triage(media: list[tuple[dict, dict]], cats: dict, injury_date: str | None) -> list[tuple[dict, dict]]:
    """What to look at first, from what is known before anything is decoded: posts after the injury, then those whose
    caption already matches a category, then photos and cover thumbnails (instant) before videos; newest first."""
    def key(pm):
        p, m = pm
        after = bool(injury_date and p["posted_at"] and p["posted_at"][:10] >= injury_date)
        said = any(_keywords(p["text"], spec) for spec in cats.values())
        return not after, not said, m["kind"] == "video"
    return sorted(media, key=key)  # stable: order() already put the newest first


async def _index(case, part, index, cats, pause, progress, emit, loaded=None):
    """Embed what the index doesn't have of this part (and the words of typed items and captions). No model is
    loaded when there is nothing new; `loaded` is one the caller keeps for several passes."""
    new = [(p, m) for p, m in part if m["id"] not in index.done]
    headed = (reel.head(index.model) or {}).get("cats", [])  # the rest are matched by their words
    typed = [f"a photo of {spec['label']}" for c, spec in cats.items() if c not in headed]
    typed = typed and [t for t in typed + reel.NOTHING if not reel.known(case, t, index.model)]
    if not new and not typed:
        return
    await _card_free(emit)
    embedder = loaded or await asyncio.to_thread(reel.Embedder, index.model)
    loop, last = asyncio.get_running_loop(), [time.monotonic()]

    def wait():  # between media, on the worker thread: paused, or the card is busy with a game stream
        while not pause.is_set() or (time.monotonic() - last[0] > 10 and busy()):
            time.sleep(0.5)
        if time.monotonic() - last[0] > 10:
            last[0] = time.monotonic()
    stats = {"frames": 0}
    try:
        stats = await asyncio.to_thread(reel.build, case, new, embedder, index,
                                        lambda ids: loop.call_soon_threadsafe(progress.send), wait)
        from .search import threaded  # a worker thread gets a sqlite connection of its own (they read and write clip_cache)
        await threaded(reel.captions, case, list({p["id"]: p for p, _ in part}.values()), embedder, index)
        if typed:
            await threaded(reel.text_vectors, case, typed, index.model, embedder)
        await asyncio.to_thread(index.save)
    finally:
        if not loaded:
            embedder.close()
    if stats["frames"]:
        emit({"type": "log", "message": f"indexed {stats['media']} photos and videos ({stats['frames']} frames)"})


def plan(case, index, part, cats: dict, seen: set, check_everything: bool, injury_date: str | None) -> list[dict]:
    """The describer's jobs for this part, best first: [{post, media, t0, t1, t, asks: {category: score}, score,
    throwback}]. A photo is one job; a video's candidate frames within MERGE_S of each other are one stretch
    (MAX_STRETCHES per video). After-injury posts come first."""
    import numpy as np
    scores, cuts = reel.judge(case, index, {c: spec["label"] for c, spec in cats.items()})
    rows, E = index.rows(), index.matrix()
    order_ = np.argsort(rows["media"], kind="stable")
    starts = dict(zip(*np.unique(rows["media"][order_], return_index=True)))
    counts = dict(zip(*np.unique(rows["media"], return_counts=True)))
    when = {p["id"]: p["posted_at"] or "" for p, _ in part}
    keys, jobs = list(cats), []
    headed = (reel.head(index.model) or {}).get("cats", [])
    for p, m in part:
        mine = order_[starts[m["id"]]:starts[m["id"]] + counts[m["id"]]] if m["id"] in starts else []
        open_ = [j for j, c in enumerate(keys) if check_everything or (m["id"], c) not in seen]
        video = m["kind"] == "video"
        hot = []  # (t, row, {category: score})
        for r in mine:
            # The head says whether a picture is worth a look, not reliably which category it is (too few labelled
            # videos per category): one of Hunt's categories over the cut opens them all for the describer.
            worth = any(keys[j] in headed and scores[r, j] >= cuts[keys[j]][video] for j in open_)
            asks = {keys[j]: float(scores[r, j]) for j in open_ if check_everything or
                    (worth if keys[j] in headed else scores[r, j] >= cuts[keys[j]][video])}
            if asks:
                hot.append((float(rows["t"][r]), int(r), asks))
        found = []
        for t, r, asks in sorted(hot):
            last = found[-1] if found else None
            if video and last and t - last["t1"] <= MERGE_S:
                last["t1"], last["frames"] = t, last["frames"] + 1
                for c, v in asks.items():
                    if v > last["asks"].get(c, -1):
                        last["asks"][c] = v
                if max(asks.values()) > last["score"]:
                    last["score"], last["t"], last["row"] = max(asks.values()), t, r
            else:
                found.append({"post": p, "media": m, "t0": t if video else None, "t1": t if video else None,
                              "t": t if video else None, "row": r, "asks": dict(asks), "score": max(asks.values()), "frames": 1})
        found = sorted(found, key=lambda j: -j["score"])[:MAX_STRETCHES]
        for job in found:  # the same picture in an older post: a repost, not something that happened after the injury
            same = np.flatnonzero((E @ E[job["row"]] >= SAME) & (rows["post"] != p["id"]) & (rows["kind"] <= reel.PHOTO))
            older = sorted(d for d in (when.get(int(rows["post"][i])) or _posted(case, int(rows["post"][i])) for i in same)
                           if d and when[p["id"]] and d[:10] < when[p["id"]][:10])
            job["throwback"] = f"the same picture was posted on {older[0][:10]}" if older else \
                (f"the caption says “{m_[0]}”" if (m_ := THROWBACK.search(p["text"] or "")) else None)
        jobs += found
    after = lambda j: timing(j["post"]["posted_at"], injury_date)[0] == "after"
    return sorted(jobs, key=lambda j: (not after(j), -j["score"]))


def _posted(case, post_id: int) -> str | None:
    r = case.rows("select posted_at from posts where id = ?", post_id)
    return r[0]["posted_at"] if r else None


async def _said(case, claims: list, cats, injury_date, emit, progress, state):
    """Captions that matched a keyword, read by the model: listed when it says the writer did it ("unclear" as
    unlikely), dropped when it is an advert or about someone else. With the model down the keyword alone lists it."""
    slots = asyncio.Semaphore(SLOTS * await vlm.width())

    async def one(p, matched):
        async with slots:
            if state["unavailable"] is None:
                try:
                    return await vlm.says(p["text"], {c: cats[c]["question"] for c in matched})
                except vlm.VLMUnavailable as e:
                    if state["unavailable"] is None:
                        emit({"type": "log", "message": f"vision model unavailable ({e}); the rest are listed unchecked"})
                    state["unavailable"] = str(e)
            return None
    answers = await asyncio.gather(*(one(p, matched) for p, _, matched, _ in claims))
    for (p, first, matched, other), answer in zip(claims, answers):
        for c, found in matched.items():
            said = "yes" if answer is None else answer.get(c, "unclear")
            if answer is not None:
                case.db.execute("insert or replace into captions_read values (?, ?, ?)", (p["id"], c, said))
            if c == ABOUT and not _names_claim(p["text"], state):  # names nothing of this claim: not filed as about it
                continue
            if said != "no" and not (c == ABOUT and said != "yes"):  # their own account of it: only a plain yes counts
                progress.found += _hit(case, emit, p, None, c, f"Caption: “{found}”", None, None,
                                       P_TEXT if said == "yes" else P_UNCLEAR, injury_date, first)
            for why in [why for c2, why in other if c2 == c][:said == "no"]:  # the caption doesn't say it: a comment or tag may
                progress.found += _hit(case, emit, p, None, c, why, None, None, P_TEXT, injury_date, first)
    claims.clear()
    progress.send()


async def _spoken(case, part, cats, injury_date, emit, progress, state, always=False):
    """What is said in each video of this part, SPEAKERS videos at a time, each listed as soon as it is heard
    (words()). Off for a pass of a review that listens on its own track beside the download (state["speech"]),
    unless `always`: a video fetched for a closer look is only here now."""
    if not vlm.WHISPER_HOST or not (always or state.get("speech", True)):
        return
    case.db.executescript(posts.EXTRA)
    started = time.monotonic()
    slots = state.get("ears") or state.setdefault("ears", asyncio.Semaphore(SPEAKERS * await vlm.width("whisper")))  # one limit for the whole run

    async def one(p, m):
        if sound.of(p) and not sound.original(p):  # someone else's sound (music, a lip-sync): not their words; hunt/sound.py reads it
            return
        async with slots:
            if (case.name, m["id"]) not in _HEARING and str(m["id"]) not in _kept(case, p).get("transcripts", {}) \
                    and time.monotonic() - started > SPEECH_S:  # this run's time for listening is used up: the next scan carries on
                state["waiting"].add(m["id"])
                return
            progress.found += await words(case, p, m, cats, injury_date, emit, state)

    await asyncio.gather(*(one(p, m) for p, m in part if m["kind"] == "video"))


async def words(case, p, m, cats, injury_date, emit, state) -> int:
    """What is said in one video that has sound worth transcribing (whisper on the model server, in the language
    spoken), kept with the post (post_extra.transcripts, transcript_times, transcript_lang) so it is transcribed
    once. A category's keywords in it are read by the model like a caption's before they are listed. The hit keeps
    every line that says it, word for word with its second in the video (hit_extra.quotes; a translation beside a
    line not in English, marked as one), and the clearest frame around the first of them. Which categories a video's
    words were read for is kept too (post_extra.speech_read). Returns the hits it made."""
    case.db.executescript(posts.EXTRA)
    key, found_here = str(m["id"]), 0
    read = set((_kept(case, p).get("speech_read") or {}).get(key, []))
    cats = {c: spec for c, spec in cats.items() if c not in read}  # read for these once: a later scan asks only for what is new
    if not cats:
        return 0
    said, lines, lang = await hear(case, p, m)
    matched = {c: found for c, spec in cats.items() if (found := _keywords(said, spec))}
    whole = _sentences(lines)  # the speech model cuts lines mid-sentence: a quote is a whole sentence
    quotes = {c: [q for q in whole if _keywords(q[1], cats[c])] for c in matched}
    if ABOUT in matched:  # only the sentences that also name something of this claim count, and they are the quote
        quotes[ABOUT] = [q for q in quotes[ABOUT] if _names_claim(q[1], state)]
        if not quotes[ABOUT] and not (not whole and _names_claim(said, state)):
            del matched[ABOUT], quotes[ABOUT]
    about = " ".join(dict.fromkeys(text for c in matched for _, text, _ in quotes[c])) or said  # the sentences that say it
    answer = None
    if matched and state["unavailable"] is None:
        try:
            answer = await vlm.says(about, {c: cats[c]["question"] for c in matched})
        except vlm.VLMUnavailable as e:
            state["unavailable"] = str(e)
    for c, found in matched.items():
        said_c = "yes" if answer is None else answer.get(c, "unclear")
        if said_c == "no" or (c == ABOUT and said_c != "yes"):  # "sue me", "surgery on my PC": only a plain yes counts
            continue
        at, end = quotes[c][0][::2] if quotes[c] else (None, None)  # when it is first said, if the server told us
        more = {"quotes": [{"t": t, "text": text, "end": till} for t, text, till in quotes[c][:60]], "lang": lang}
        if quotes[c]:  # the first of them, for a report to print: "states, '<said>' (at 0:42)"
            more["said_at"], more["said"] = quotes[c][0][:2]
        if more["quotes"] and lang and lang not in ("en", "english") and state["unavailable"] is None:
            for q, english in zip(more["quotes"], await vlm.translate([q["text"] for q in more["quotes"][:20]]) or []):
                q["translation"] = english
        path = case.dir / m["file"]
        t = at if at is not None else (m.get("duration") or 6) / 3
        more["frame_t"] = round(t + 0.5, 1)
        shot = await asyncio.to_thread(reel.clearest, path, t + 0.5, case.dir / "frames" / f"{path.stem}_{int(t * 10):06d}_said.jpg",
                                       960, 1.0)  # the speaker, sharp: the screenshot she would take
        if at is not None and (looped := await _clip(case, m, at, end or at + 4)):  # what is said, heard while it plays
            more["clip"] = looped
        hit = _insert(case, p, m, c, f"{SAID} “{quotes[c][0][1] if quotes[c] else found}”", at, end or at,
                      P_TEXT if said_c == "yes" else P_UNCLEAR, injury_date,
                      case._store(shot.read_bytes(), "jpg")[1] if shot else m.get("still") or m["file"], more)
        if hit:
            found_here += 1
            emit(_hit_event(case, hit))
    if state["unavailable"] is None:  # with the model down nothing was read: the next scan reads it
        extra = _kept(case, p)
        extra.setdefault("speech_read", {})[key] = sorted(read | set(cats))
        case.db.execute("insert or replace into post_extra values (?, ?)", (p["id"], json.dumps(extra)))
    return found_here


SPEAKERS = 4  # videos listened to at once per whisper server (vlm.width("whisper"))


def _sentences(lines: list) -> list[tuple[float, str, float | None]]:
    """A transcript's lines as whole sentences, word for word: [(the second it starts, the words, the second the
    next one starts or None)]. The speech model cuts a line every 60 characters or so, mid-sentence and even
    mid-word; when it keeps each line's leading space the lines join exactly as they were said."""
    spaced = any(line[:1].isspace() for _, line in lines[1:])  # else the spaces were trimmed: put one between lines
    out, words, start = [], "", None
    for i, (t, line) in enumerate(lines):
        start = t if start is None else start
        words += line if spaced or not words else " " + line
        if words.rstrip().endswith((".", "!", "?", "…")) or len(words) > 400:
            out.append((start, " ".join(words.split()), lines[i + 1][0] if i + 1 < len(lines) else None))
            words, start = "", None
    if words.strip():
        out.append((start, " ".join(words.split()), None))
    return out


SPEECH_S = 3600  # seconds of a run spent transcribing, most promising videos first: 300 one-minute videos fit many times over
QUICK = SLOTS  # the first few candidates (one round of the describer) are described, face-checked and shown before the rest are started
CHUNK = 24  # ...and the rest in groups this size, so hits keep arriving through a long pass


async def _describe(case, part, jobs, cats, limits, injury_date, emit, pause, progress, tmp: Path, state, opened=()):
    """Screenshots' text, then one describer call per job, SLOTS at a time; then the hits, with their faces checked
    before they are shown. With the describer down the candidates are still listed, undescribed. `opened`: videos
    fetched for a closer look ([(post, media)]), heard here while they exist."""
    for p, m in part:
        if m["kind"] == "screenshot":
            text = " ".join(await _ocr(case.dir / m["file"], emit))
            for c, spec in cats.items():
                if found := _keywords(text, spec):
                    progress.found += _hit(case, emit, p, m, c, f"Screenshot text: “{found}”", None, None, P_TEXT,
                                           injury_date, m["file"])
    listening = asyncio.gather(_spoken(case, part, cats, injury_date, emit, progress, state),  # while the pictures are described
                               _spoken(case, list(opened), cats, injury_date, emit, progress, state, True))
    if not jobs:
        await listening
        return
    await _card_free(emit)
    slots = asyncio.Semaphore(SLOTS * await vlm.width())

    async def one(job):
        async with slots:
            await pause.wait()
            if job["n"] >= DESCRIBE_MAX and state["unavailable"] is None:
                return [], None  # over this run's budget: not even its frames are cut
            m, path = job["media"], case.dir / job["media"]["file"]
            if m["kind"] == "video":
                n = min(vlm.MAX_FRAMES, max(2, round(job["t1"] - job["t0"]) + 2))
                shots = await asyncio.to_thread(reel.stills, path, job["t0"], job["t1"], n, tmp)
                frames, times = [str(f) for _, f in shots], [t for t, _ in shots]
            else:
                frames, times = [str(path)], None
            answer = None
            if state["unavailable"] is None and frames and job["n"] < DESCRIBE_MAX:
                started = time.monotonic()
                try:
                    answer = await vlm.describe(frames, {c: cats[c]["question"] for c in job["asks"]}, limits, times) \
                        or {"shows": "the vision model gave no usable answer", "answers": {}}
                    progress.judged(time.monotonic() - started)
                except vlm.VLMUnavailable as e:
                    if state["unavailable"] is None:
                        emit({"type": "log", "message": f"vision model unavailable ({e}); the rest are listed unchecked"})
                    state["unavailable"] = str(e)
            return frames, answer

    for n, job in enumerate(jobs):
        job["n"] = n
    try:
        for group in [jobs[:QUICK]] + [jobs[i:i + CHUNK] for i in range(QUICK, len(jobs), CHUNK)]:
            await _awake(state)
            await _listed(case, group, await asyncio.gather(*(one(j) for j in group)), cats, injury_date, emit, progress,
                          tmp, state)
    finally:
        await listening
    if not state.get("keep") and not state.get("hold"):
        await vlm.unload()  # the next part's picture model needs the card


STARTING = "Hunt is starting up: the first review in a while takes about 30 seconds longer."  # the app's mock.js says the same


async def wake(emit) -> bool:
    """Every describer server loaded before the first picture, with a notice (a short toast in the app) when one has to
    start cold. Once per scan by itself: a second call finds them loaded or loading."""
    if await vlm.cold():
        emit({"type": "notice", "message": STARTING, "at": time.time()})
    return await vlm.warm()


async def _awake(state) -> None:
    """Before a batch for the describer: if it was in the model server's memory and no longer is (another program
    on the same server asked for a different model), load it once now and count it, with the seconds it took."""
    up = await vlm.loaded()
    if up or up is None:
        state["seen_loaded"] = state.get("seen_loaded") or bool(up)
        return
    if state.get("seen_loaded") and state["unavailable"] is None:
        started = time.monotonic()
        await vlm.warm()
        state["reloads"] = state.get("reloads", 0) + 1
        state["reload_s"] = state.get("reload_s", 0.0) + time.monotonic() - started


async def _listed(case, jobs, answers, cats, injury_date, emit, progress, tmp: Path, state):
    """The describer's answers as hits: stored, their faces checked, then shown."""
    fresh = []
    for job, (frames, answer) in zip(jobs, answers):
        p, m = job["post"], job["media"]
        progress.step(m)
        if job["n"] >= DESCRIBE_MAX and state["unavailable"] is None:
            continue  # over this run's budget: stays in the reel, described by the next scan
        if answer and answer.get("image", "photo") != "photo":
            continue  # a poster, cartoon, screenshot, collage or old photo isn't evidence of what the subject does
        said_all = (answer or {}).get("answers") or {}
        file = looped = None
        for c in (c for c in cats if c in job["asks"]):
            said = said_all.get(c, "unclear")
            # Asked several things at once, the model hedges "unclear" on ones the picture plainly doesn't show;
            # beside a firm "yes" that's noise.
            if said == "no" or said == "unclear" and "yes" in said_all.values() or \
                    (answer and answer.get("people") == "none" and c in SEEN_ON_A_PERSON):  # nobody in the picture
                case.db.execute(f"delete from hits where {UNDESCRIBED}", (p["id"], m["id"], c, job["t0"]))
                continue
            if file is None:
                file = m["file"]
                if m["kind"] == "video":  # a video hit shows its best frame, kept as evidence (the report's), and loops its clip
                    shot = await asyncio.to_thread(reel.clearest, case.dir / m["file"], job["t"], tmp / f"hit_{m['id']}_{job['t']}.jpg")
                    file = case._store(shot.read_bytes(), "jpg")[1] if shot else m["file"]
                    looped = await _clip(case, m, job["t0"], job["t1"])
            p_hit = P_UNCLEAR if said == "unclear" else \
                P_YES_MANY if job["frames"] > 1 or (c in CATEGORIES and job["asks"][c] >= SURE) else P_YES_ONCE
            what = _unweighed(answer["shows"]) if answer and answer.get("shows") else \
                f"Picked by the picture search for “{cats[c]['label']}”, not yet described"
            extra = {"head": round(job["asks"][c], 3), "text": (answer or {}).get("text") or []}
            if (answer or {}).get("looks"):  # a tattoo or the hair colour the picture shows (none on a child's picture)
                extra["looks"] = [x | {"t": job["t"] if m["kind"] == "video" else None} for x in answer["looks"]]
            if m["kind"] == "video":
                extra["frame_t"] = job["t"]  # the second of the frame kept: what an exhibit shows
                if looped:
                    extra["clip"] = looped
            if job.get("throwback"):
                what, p_hit = f"{what} (may be an old picture: {job['throwback']})", min(p_hit, P_UNCLEAR)
                extra["throwback"] = job["throwback"]
            hit = _insert(case, p, m, c, what, job["t0"], job["t1"], p_hit, injury_date, file, extra)
            fresh += [hit] if hit else []
    await _faces(case, emit)
    for hit in fresh:
        emit(_hit_event(case, hit))
    progress.found += len(fresh)
    progress.send()


FACE = "face"  # the category of a picture kept for showing the account's main face clearly
SAID = "Said in the video:"  # how a hit for something spoken begins; the words follow in “ ”
PHYSICAL = ("activity", "lifting", "sport", "walks", "driving", "travel")  # the categories of something physical being done
FACE_HITS = 8  # ...at most this many a case
FACE_FEW, SMALL = 3, 50  # ...or this many for an account with fewer posts than SMALL
WHO = {"him": "matches the reference face", "other": "a different face from the reference", "unknown": None}  # all Hunt may say of who it is


async def _clear_faces(case, injury_date, emit) -> int:
    """The pictures that show the face in most of the confirmed accounts' posts best (face.gallery), as FACE hits,
    best first. The sentence says what the picture shows and whose face it is only as far as Hunt knows: the one
    the account shows most. How many were added."""
    # a small account gets fewer: 8 faces were a third of a 26-moment reel (2026-12-05)
    cap = FACE_HITS if case.rows("select count(*) as n from posts")[0]["n"] >= SMALL else FACE_FEW
    if (had := case.rows("select count(*) as n from hits where category = ?", FACE)[0]["n"]) >= cap:
        return 0
    try:
        from . import face
        from .search import threaded  # its own sqlite connection: the case's one never serves two threads
        clearest = (await threaded(face.gallery, case)).get("clearest") or [] if face.basis(case) else []
    except Exception as e:  # OpenCV or the face models not installed
        emit({"type": "log", "message": f"clear faces not listed ({e})"})
        return 0
    by, n = {p["id"]: p for p in posts.list_posts(case)}, 0
    for c in clearest[:cap - had]:
        p = by[c["post_id"]]
        file = c["file"] if c["file"].startswith("evidence/") else case._store((case.dir / c["file"]).read_bytes(), "jpg")[1]
        n += _hit(case, emit, p, next((m for m in p["media"] if m["id"] == c["media_id"]), None), FACE,
                  "A clear, front-on view of the face that appears most often in this account's posts",
                  c["t"], c["t"], 0.5 + 0.45 * c["clarity"], injury_date, file)
    return n


async def _faces(case, emit):
    """Hits' pictures not looked at yet: where the children's faces are, and whether a face is the subject's,
    one-to-one against the case's reference photos and its confirmed accounts' profile photos (face.py). The
    result is stored with the hit; nothing is searched, and no face is kept."""
    todo = case.rows("select h.id, h.file from hits h left join hit_extra x on x.hit_id = h.id "
                     "where h.file is not null and (x.extra is null or json_extract(x.extra, '$.faces') is null)")
    files = sorted({h["file"] for h in todo if Path(h["file"]).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")})
    if not files:
        return
    try:
        from . import face
        # no picture of the subject, or face comparison switched off for this case: who stays "unknown"
        refs = face.subject_photos(case) if face.basis(case) else []
        found = dict(zip(files, await asyncio.to_thread(face.people, refs, [case.dir / f for f in files], bool(refs))))
    except Exception as e:  # OpenCV or the face models not installed: say so once, list the hits anyway
        emit({"type": "log", "message": f"faces not checked ({e})"})
        return
    for h in todo:
        if f := found.get(h["file"]):
            _extra(case, h["id"], {"children": f["children"], "faces": f["faces"]})
            case.db.execute("update hits set who = ?, blur = ? where id = ?", (f["who"], int(bool(f["children"])), h["id"]))


def _extra(case, hit_id: int, more: dict):
    had = case.rows("select extra from hit_extra where hit_id = ?", hit_id)
    case.db.execute("insert or replace into hit_extra values (?, ?)",
                    (hit_id, json.dumps(json.loads(had[0]["extra"]) | more if had else more)))


_HEARING = {}  # (case, media id) -> the transcription under way: a second asker waits for it instead of starting another


def _kept(case, p) -> dict:
    had = case.rows("select extra from post_extra where post_id = ?", p["id"])
    return json.loads(had[0]["extra"]) if had else {}


async def hear(case, p, m) -> tuple[str, list, str | None]:
    """What is said in this video: (the words, [[seconds in, line], ...], the language). Transcribed once and kept
    with the post; asked for again while that is under way (a review pass and the listening that runs beside the
    download), the second asker waits for the first."""
    key = (case.name, m["id"])
    if key not in _HEARING:
        _HEARING[key] = asyncio.ensure_future(_hear(case, p, m))
        _HEARING[key].add_done_callback(lambda _: _HEARING.pop(key, None))
    return await asyncio.shield(_HEARING[key])


async def _hear(case, p, m):
    case.db.executescript(posts.EXTRA)
    extra, key = _kept(case, p), str(m["id"])
    if key in extra.get("transcripts", {}):
        return extra["transcripts"][key], (extra.get("transcript_times") or {}).get(key) or [], (extra.get("transcript_lang") or {}).get(key)
    wav = await asyncio.to_thread(reel.voice, case.dir / m["file"])
    said, lines, lang = await vlm.transcribe(wav) if wav else ("", [], None)
    said, lines, extra = said[:20000], lines[:600], _kept(case, p)  # read again: the post's other video may have been kept meanwhile
    for name, value in (("transcripts", said), ("transcript_times", lines), ("transcript_lang", lang)):
        extra.setdefault(name, {})[key] = value
    case.db.execute("insert or replace into post_extra values (?, ?)", (p["id"], json.dumps(extra)))
    return said, lines, lang


def busy() -> bool:
    """Is the graphics card encoding a game stream or a recording right now (NVENC sessions)? False without one."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=encoder.stats.sessionCount", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return bool(out) and int(out[0]) > 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


async def _card_free(emit):
    """Wait, before loading a model, while a game stream is using the graphics card."""
    told = False
    while await asyncio.to_thread(busy):
        if not told:
            emit({"type": "log", "message": "waiting for the graphics card: a game stream or recording is using it"})
            told = True
        await asyncio.sleep(15)


def _hit_event(case, hit_id: int) -> dict:
    """A `hit` job event: the hit as hits() gives it, plus what the app's Fetch pop-up shows without asking again:
    `clip` as the reel API serves it (the clip kept of the moment, or a saved video's own stretch; None for a photo or
    a caption) and `platform`. `posted_at` is the hit's own."""
    h = _query(case, "where h.id = ?", hit_id)[0]
    clip = None
    if h["clip"]:
        clip = f"/evidence/{case.name}/{Path(h['clip']).name}"
    elif h["media_kind"] == "video" and h["t0"] is not None:
        f = case.rows("select file from media where id = ? and kind = 'video'", h["media_id"])
        if f and f[0]["file"]:
            clip = f"/evidence/{case.name}/{Path(f[0]['file']).name}#t={max(h['t0'] - 1, 0):.1f},{(h['t1'] or h['t0']) + 2:.1f}"
    return {"type": "hit"} | h | {"clip": clip, "platform": h["source"]}


def hits(case) -> list[dict]:
    """Every hit with its post's source, date, link and caption, newest post first."""
    case.db.executescript(SCHEMA)
    return _query(case)


def _query(case, where: str = "", *args) -> list[dict]:
    return [_shape(h) for h in case.rows(
        "select h.*, p.source, p.posted_at, p.url, p.text as caption, m.kind as media_kind, "
        "json_extract(e.extra, '$.from') as seen_from, json_extract(e.extra, '$.audience') as audience, "
        "json_extract(e.extra, '$.audience_flag') as audience_flag, x.extra as more from hits h "
        "join posts p on p.id = h.post_id left join media m on m.id = h.media_id "
        "left join post_extra e on e.post_id = h.post_id left join hit_extra x on x.hit_id = h.id "
        f"{where} order by p.posted_at is null, p.posted_at desc, h.t0, h.id", *args)]


def set_status(case, hit_id: int, status: str) -> dict:
    """The investigator's call on a hit: kept, not relevant, in report (or back to new). Audited."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    case.db.executescript(SCHEMA)
    if not case.db.execute("update hits set status = ? where id = ?", (status, hit_id)).rowcount:
        raise KeyError(f"no hit {hit_id}")
    case.audit("hit status", {"hit": hit_id, "status": status})
    return _query(case, "where h.id = ?", hit_id)[0]


def wanted(case, look_for: list[str]) -> list[str]:
    """What to look for: always their own words about the accident, injury or claim (ABOUT) first, then what was
    asked, then the vehicles the case lists ("silver Ford F-150"): theirs in a post is a moment to show. A case
    that names nothing still looks for everything (categories())."""
    cars = [similar.vehicle_words(v) for v in similar.of_case(case)]
    asked = [i for i in look_for if i.strip()]
    marks = [f"{TATTOO}{t}" for t in tattoos(case)]  # a tattoo the file or her notes describe
    return ([ABOUT] if asked and ABOUT not in asked else []) + list(look_for) + \
        [c for c in dict.fromkeys(cars + marks) if c not in look_for]


TATTOO = "tattoo: "  # a look-for item for a described tattoo: "tattoo: rose on left forearm"
# "tattoo of a rose on her left forearm", "rose tattoo on left forearm", "Tattoos: rose (left forearm); skull, right calf"
_TATTOO_OF = re.compile(r"\btattoo(?:ed)?\s+(?:of\s+)?(?:an?\s+|the\s+)?(?!(?:on|across|along)\b)([a-z][\w' -]{1,40}?)(?:\s+(?:on|across|along)\s+(?:the\s+|her\s+|his\s+|their\s+)?([a-z][\w -]{2,30}))?(?=[.;,\n)]|$| and\b)", re.I)
_X_TATTOO = re.compile(r"\b([a-z][\w' -]{1,30}?)\s+tattoos?\s+(?:on|across|along)\s+(?:the\s+|her\s+|his\s+|their\s+)?([a-z][\w -]{2,30}?)(?=[.;,\n)]|$| and\b)", re.I)
_TATTOO_LIST = re.compile(r"\btattoos?\s*[:\-]\s*([^\n]+)", re.I)
_NOT_A_TATTOO = re.compile(r"^(?:unknown|none|no|n/?a|not known|unclear)\b", re.I)


def tattoos(case) -> list[str]:
    """Tattoos described in the subject file or her notes, as "what on where" ("rose on left forearm"): the investigator knows
    race, height and weight from the file, and a tattoo only once someone saw it . [] for none."""
    from . import intake, notes
    texts = []

    def strings(v):
        if isinstance(v, str):
            texts.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                strings(x)
        elif isinstance(v, list):
            for x in v:
                strings(x)
    try:
        strings(intake.subject_file(case))
        strings([n["text"] for n in notes.list_notes(case) if not n.get("replaced_by")])
    except Exception:  # noqa: BLE001  a case from before notes or the file: nothing described
        pass
    return list(dict.fromkeys(t for x in texts for t in tattoos_in(x)))[:5]  # each text alone: one form never hides another


def tattoos_in(text: str) -> list[str]:
    out = []
    for m in _TATTOO_LIST.finditer(text):  # "Tattoos: rose (left forearm); skull, right calf"
        for part in re.split(r"[;/]|\band\b", m[1]):
            part = re.sub(r"\s*\(([^)]*)\)", r" on \1", part).strip(" ,.")
            what, _, where = (part.split(",", 1) + [""])[0], None, None
            if "," in part:
                what, where = [x.strip() for x in part.split(",", 1)]
                part = f"{what} on {where}"
            if part and not _NOT_A_TATTOO.match(part):
                out.append(part)
    if not out:
        for m in [*_TATTOO_OF.finditer(text), *_X_TATTOO.finditer(text)]:
            what, where = m[1].strip(), (m[2] or "").strip()
            if not _NOT_A_TATTOO.match(what) and what.lower() not in ("on", "s"):
                out.append(f"{what} on {where}" if where else what)
    return list(dict.fromkeys(re.sub(r"\s+", " ", t.lower()) for t in out))[:5]


def tattoo_spec(described: str) -> dict:
    """A described tattoo as a category: the picture search looks for the design on skin; the describer is asked for
    it on that body part, on either side (a selfie is mirrored), and describes what it sees. A hit never says whose."""
    what, _, where = described.partition(" on ")
    what = what if re.match(r"(?:an?|the|some|two|three)\b", what) or what.endswith("s") else f"{'an' if what[:1] in 'aeiou' else 'a'} {what}"
    part = re.sub(r"\b(?:left|right|lft|rt|l|r)\b\.?", "", where, flags=re.I).strip() or "the body"
    words = [w for w in re.findall(r"[a-z]{3,}", what.lower()) if w not in ("tattoo", "the", "and", "with")]
    return {"label": f"tattoo: {described}",
            "prompts": [f"a photo of a tattoo of {what} on a person's {part}", f"a close-up photo of a tattoo of {what}",
                        f"a photo of a person with {what} tattooed on their skin"],
            "keywords": [rf"\b{re.escape(w)}\w*\s+(?:\w+\s+){{0,2}}tattoo" for w in words] + [rf"tattoo\w*\s+(?:\w+\s+){{0,3}}{re.escape(w)}" for w in words],
            "question": f"a tattoo that shows {what} on a person's {part} (either side: a selfie is mirrored); another design, "
                        f"or {what} that is not a tattoo, does not count"}


def categories(look_for: list[str]) -> dict[str, dict]:
    """The wizard's keys as their CATEGORIES entry; any other text as a custom item. A case that names nothing looks
    for everything Hunt knows (a case from the first screen has an empty list: the scan, the Reel and the watch all
    come through here, so they agree)."""
    if not [i for i in look_for if i.strip()]:
        return WORDS | CATEGORIES
    out = {}
    for item in look_for:
        item = item.strip()
        if item in WORDS or item in CATEGORIES:
            out[item] = (WORDS | CATEGORIES)[item]
        elif item.lower().startswith(TATTOO):
            out[item] = tattoo_spec(item[len(TATTOO):].strip())
        elif item:
            out[item] = {"label": item, "prompts": [f"a photo of {item}"], "keywords": [re.escape(item.lower())],
                         "question": item}
    return out


def order(all_posts: list[dict], injury_date: str | None) -> list[dict]:
    """After the injury newest first, then the before-injury baseline newest first; undated last."""
    key = lambda p: p["posted_at"] or ""
    from .collect import telling_first  # within each part, the posts that tell most about the person first
    first = lambda ps: telling_first(sorted(ps, key=key, reverse=True), lambda p: p.get("text"), lambda p: p.get("extra") or {})  # noqa: E731
    if not injury_date:
        return first(all_posts)
    after = [p for p in all_posts if p["posted_at"] and p["posted_at"][:10] >= injury_date]
    rest = [p for p in all_posts if not (p["posted_at"] and p["posted_at"][:10] >= injury_date)]
    return first(after) + first(rest)


def timing(posted_at: str | None, injury_date: str | None) -> tuple[str | None, int | None]:
    """('before'|'after', days after the injury) for a post date; (None, None) if either is unknown."""
    if not posted_at or not injury_date:
        return None, None
    days = (date.fromisoformat(posted_at[:10]) - date.fromisoformat(injury_date)).days
    return ("after" if days >= 0 else "before"), days


def capped(p: float) -> tuple[float, str]:
    p = min(p, P_CAP)
    return p, verdict(p)


WEIGHT = vlm.WEIGHT  # guessed weights and "heavy": one list, in vlm.py, for the scan and every later reader


def _unweighed(text: str) -> str:
    """The vision model's description without any weight it guessed despite being told not to."""
    return WEIGHT.sub("", text).strip()



async def _ocr(path, emit) -> list[str]:
    """A screenshot's words: Apple Vision on a Mac, the vision model anywhere else. Given up after OCR_TIMEOUT:
    Vision can block forever inside VNRecognizeTextRequest when several processes use it at once, and that must
    not hang the scan. The stuck thread can't be interrupted, so it's left behind and the screenshot gets no text."""
    try:
        if sys.platform == "darwin" and not vlm.HOST:
            return await asyncio.wait_for(asyncio.to_thread(photo.read_text, str(path)), OCR_TIMEOUT)
        return await asyncio.wait_for(vlm.read(str(path)), OCR_TIMEOUT)
    except asyncio.TimeoutError:
        emit({"type": "log", "message": f"text reading timed out on {Path(path).name}; skipped"})
    except vlm.VLMUnavailable:
        pass
    return []


def _keywords(text: str, spec: dict) -> str | None:
    """The first keyword match with a little context, or None."""
    if not text:
        return None
    m = re.search(r"\b(?:" + "|".join(spec["keywords"]) + r")\b", text, re.I)
    if not m:
        return None
    a, b = max(0, m.start() - 40), min(len(text), m.end() + 40)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


def _tags(post, cats: dict) -> list[tuple[str, str]]:
    """(category, why) from an imported post's own tags (a Facebook check-in, feeling/activity or life event, in
    English, Spanish or French; hunt.facebook.categories)."""
    if not post.get("extra"):
        return []
    from . import facebook
    return [(key, why) for key, why in facebook.categories(post["extra"] | {"source": post["source"]}) if key in cats]


def _hit(case, emit, post, media, category, what, t0, t1, p, injury_date, file, blur=False) -> bool:
    """Record a hit and emit it; False if this exact one was already found by an earlier scan."""
    hit = _insert(case, post, media, category, what, t0, t1, p, injury_date, file, None, blur)
    if hit:
        emit(_hit_event(case, hit))
    return bool(hit)


UNDESCRIBED = ("post_id = ? and coalesce(media_id, 0) = coalesce(?, 0) and category = ? and coalesce(t0, -1) = coalesce(?, -1) "
               "and status = 'new' and what like '%not yet described'")


async def _clip(case, m, t0, t1) -> str | None:
    """A kept clip of the moment (a second before to two after) from a video Hunt opened and won't keep, as evidence;
    None for a saved video (the app plays its own stretch of it), a photo, or no time. the owner: in review she sees the
    moment on loop, never a still; stills are for the report."""
    if m["kind"] != "video" or t0 is None or not Path(m["file"]).is_absolute():  # opened videos sit in a temp folder; saved ones under the case
        return None
    out = await asyncio.to_thread(reel.clip, m["file"], max(t0 - 1, 0), (t1 if t1 is not None else t0) + 2,
                                  Path(m["file"]).parent / f"clip_{t0:.1f}.mp4")
    return case._store(out.read_bytes(), "mp4")[1] if out else None


def _insert(case, post, media, category, what, t0, t1, p, injury_date, file, extra=None, blur=False) -> int | None:
    """Record a hit; its id, or None if this exact one was already there. A hit listed while the describer was
    down is replaced by its description."""
    if not what.endswith("not yet described"):
        case.db.execute(f"delete from hits where {UNDESCRIBED}", (post["id"], media and media["id"], category, t0))
    p, said = capped(p)
    when, days = timing(post["posted_at"], injury_date)
    cur = case.db.execute(
        "insert or ignore into hits (post_id, media_id, category, what, t0, t1, verdict, p, timing, days_after, file,"
        " blur, created) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (post["id"], media and media["id"], category, what[:300], t0, t1, said, p, when, days, file, int(bool(blur)),
         now()))
    if not cur.rowcount:
        return None
    if extra:
        _extra(case, cur.lastrowid, extra)
    return cur.lastrowid


class _Progress:
    """`scan` events: items checked of total, and an ETA from the measured rate."""

    def __init__(self, emit, todo, media):
        self.emit, self.found = emit, 0
        self.total = sum(1 for p in todo if not p["media"]) + len(media)
        self.photos = sum(m["kind"] != "video" for _, m in media)
        self.videos = sum(m["kind"] == "video" for _, m in media)
        self.checked, self.left, self.vlm_s = 0, {}, []
        self.send()

    def done(self, n):
        self.checked += n
        self.send()

    def planned(self, jobs, media):
        """After the index: media without candidates are done; the rest wait for the describer."""
        for job in jobs:
            self.left[job["media"]["id"]] = self.left.get(job["media"]["id"], 0) + 1
        self.done(sum(1 for _, m in media if m["id"] not in self.left))

    def judged(self, seconds):
        self.vlm_s = (self.vlm_s + [seconds])[-5:]  # a rolling rate

    def step(self, m):
        self.left[m["id"]] -= 1
        if not self.left[m["id"]]:
            del self.left[m["id"]]
            self.checked += 1
        self.send(media_id=m["id"])  # the app lights up the tile being checked

    def finish(self):
        self.checked = self.total
        self.send(eta=0)

    def send(self, eta=None, media_id=None):
        if eta is None and self.vlm_s:
            eta = round(statistics.mean(self.vlm_s) * sum(self.left.values()) / SLOTS)
        self.emit({"type": "scan", "checked": self.checked, "total": self.total, "photos": self.photos,
                   "videos": self.videos, "found": self.found, "eta_s": eta, "media_id": media_id})


def _shape(h: dict) -> dict:
    h["blur"] = bool(h["blur"])
    # Seen only as a ~640 px grid thumbnail: the app says "open the post to confirm" until it's captured in full.
    h["from_grid"] = h["media_kind"] == "grid" or h["seen_from"] == "grid"
    for k in ("t0", "t1"):
        h[k] = None if h[k] is None else round(h[k], 1)
    more = json.loads(h.get("more") or "{}")
    h["children"], h["throwback"], h["text"] = more.get("children") or [], more.get("throwback"), more.get("text") or []
    h["who_text"], h["clear_face"] = WHO.get(h["who"]), h["category"] == FACE
    h["quotes"], h["lang"] = more.get("quotes") or [], more.get("lang")  # something said: every line, word for word, with its second
    h["said"], h["said_at"] = more.get("said"), more.get("said_at")  # ...and the whole first sentence, with the second it starts
    h["frame_t"] = more.get("frame_t")  # the second of the frame the hit kept (its file), for an exhibit
    h["clip"] = more.get("clip")  # the moment as a short MP4 kept from a video that wasn't (scan._clip): what review loops
    if h["media_kind"] == "cover":  # a video Hunt holds only the cover of: the post is still a video
        h["media_kind"] = "video"
    h["keep_reason"] = keep.reason({"text": h.get("caption")}, [h])  # the investigator: subject_in_frame, activity or place (else None)
    return {k: h[k] for k in ("id", "post_id", "media_id", "media_kind", "category", "what", "quotes", "said", "said_at", "frame_t", "lang", "clear_face", "clip", "t0",
                              "t1", "verdict", "p", "timing", "days_after", "status", "who", "who_text", "file", "source", "posted_at", "url", "caption", "blur",
                              "from_grid", "audience", "audience_flag", "children", "throwback", "text", "keep_reason")}
