"""Photo → what a local vision model can see that places it (M3).

The model runs in Ollama on this machine, or, with HUNT_VLM_HOST set, on a model server that speaks the
OpenAI API (llama-swap or llama-server on the PC with the graphics card). Open VLMs hallucinate geolocation reasoning (the project notes,
GeoRC), so the prompt makes the model write what it sees before it decides, allows
"unknown" everywhere, and keeps each country's `why` to one concrete visible clue.
Treat the result as hypotheses for hunt/clues.py, not evidence.
"""

import asyncio
import base64
import io
import json
import math
import os
import time
import re

import httpx
import phonenumbers
from PIL import Image, ImageOps

URL = "http://localhost:11434/api/chat"
# The instruct tag, not plain qwen3-vl:4b: that is the thinking variant, which spent 117s and
# 3,000+ tokens on one photo (and once never finished) for the same answer instruct gives in ~10s.
MODEL = os.environ.get("HUNT_VLM", "qwen3-vl:4b-instruct")
# Unset: Ollama on this machine. Set (HUNT_VLM_HOST=http://127.0.0.1:8090): an OpenAI-style server, asked for HUNT_VLM
# by name. Ollama on the host PC can't start a model (its llama-server is missing), so the PC always sets this.
# Several, comma separated, are tried in order and the first that answers within PICK_S seconds is used
# (HUNT_VLM_HOST=http://<a machine of its own>:8091,http://127.0.0.1:8090): a describer on a card where nobody else's
# model can push it out, with this machine's shared server to fall back on (pick()).
HOSTS = [h.strip().rstrip("/") for h in os.environ.get("HUNT_VLM_HOST", "").split(",") if h.strip()]
HOST = HOSTS[0] if HOSTS else ""
PICK_S, PICK_EVERY = 2, 30  # seconds a server has to answer; seconds a choice stands before it is asked again
_picked = [0.0]
# The helper machines answering now (every host but the last, shared one), by what each serves (its /v1/models): an 8 GB
# card may hold only the describer or only whisper. Calls take turns among them; one that fails or is busy leaves its
# list until the next pick() (a render or the art check took its card back).
_live: list[str] = []  # helpers serving the describer
_ears: list[str] = []  # helpers serving whisper
_rr = [0]
# Speech to text: an OpenAI-style /v1/audio/transcriptions (whisper behind llama-swap). The whisper helpers and the
# last server given take turns going first (whisper-server hears one file at a time), each falling back to the others;
# a server that can't is passed over for PICK_EVERY seconds. HUNT_WHISPER_HOST pins it to one. Unset: videos
# aren't transcribed.
WHISPER_PINNED = os.environ.get("HUNT_WHISPER_HOST", "").rstrip("/")
WHISPER_HOST = WHISPER_PINNED or (HOSTS[-1] if HOSTS else "")
_deaf: dict[str, float] = {}  # server -> when it last couldn't transcribe
_turn = [0]  # whisper-server hears one file at a time: with two servers, calls take turns going first (twice as fast)
WHISPER = os.environ.get("HUNT_WHISPER", "whisper")
TIMEOUT = 180  # seconds for one answer; a cold model load alone can take ~20
MAX_TOKENS = 1024  # an observation is ~200-350 tokens; a cap stops a looping model early
MAX_SIDE = 1280  # px; larger photos cost tokens and time without sharper text
# Ollama's default context is 32k tokens, which made this 4B model take 8.2 GB, mostly empty cache. A call
# needs ~1.3k (image ~1.2k, prompt, answer); observe() at most ~2.8k with its 1,024-token cap.
CONTEXT = 4096
# Text and speech only (the assistant and the case chat), and only when she sets it: the model server on another computer
# of her own, e.g. HUNT_CHAT_HOST=http://100.x.y.z:8090 for a PC on her private network (llama-swap or anything else
# that speaks the OpenAI API). When it's set this Mac's model is never used for them; photos and videos never go there.
CHAT_HOST = os.environ.get("HUNT_CHAT_HOST", "").rstrip("/")
CHAT_MODEL = os.environ.get("HUNT_CHAT_MODEL", "gemma-4-26b-a4b")  # one model for chat, assistant and investigator: 0 refusals of 16, no swaps (judge, 2026-12-05)
COUNTRIES = {r.lower() for r in phonenumbers.SUPPORTED_REGIONS}  # ISO 3166-1 alpha-2, territories included
ALIASES = {"uk": "gb"}
CLUES = ("road_markings", "plates", "signs", "poles_bollards", "architecture", "vegetation_terrain", "sun_shadows")


class VLMUnavailable(Exception):
    """Ollama isn't running, the model isn't pulled, or it didn't answer in time."""


_text = {"type": "string"}
# Keys are generated in this order, so the model describes and collects clues
# before it names countries, a place, or ranks the candidates.
SCHEMA = {
    "type": "object",
    "properties": {
        "scene": _text,
        "text": {"type": "array", "items": _text, "maxItems": 20},
        "language": _text,
        "signs": _text,
        "road_markings": _text,
        "driving_side": {"enum": ["left", "right", "unknown"]},
        "plates": _text,
        "poles_bollards": _text,
        "architecture": _text,
        "vegetation_terrain": _text,
        "sun_shadows": _text,
        "countries": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "properties": {"code": _text, "why": _text}, "required": ["code", "why"]}},
        "place": {"type": ["string", "null"]},
        "candidates_ranked": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["scene", "text", "language", "signs", "road_markings", "driving_side", "plates", "poles_bollards",
                 "architecture", "vegetation_terrain", "sun_shadows", "countries", "place", "candidates_ranked"],
}

PROMPT = """You help an investigator work out where a photo was taken. Fill the JSON fields in order: \
describe what you see first, then decide.

scene: one sentence on what the photo shows.
text: every legible piece of text, copied verbatim in its original script.
language: ISO 639-1 code of that text, or "unknown".
signs, road_markings, plates, poles_bollards, architecture, vegetation_terrain, sun_shadows: a short concrete \
description of what is visible for each (colours, shapes, materials, plant types), e.g. "red-and-white striped \
bollards", "pine forest on steep slopes". Write "unknown" only when nothing of that kind is visible.
driving_side: "left" or "right" only if traffic, road markings or signs show it; otherwise "unknown".
countries: up to 3 lowercase ISO 3166-1 alpha-2 codes, best first. Each why names one or two concrete \
visible clues in under 15 words.
place: the most specific place the evidence supports, written "town, region, country" \
(e.g. "Bergen, Vestland, Norway"). If text names a place, use it. Give only the region or country when that is \
all the evidence supports, or null if you can't tell.
candidates_ranked: indexes of the candidate places that fit the evidence, most likely first.

Never invent text, plates or signs that aren't there. Ignore people: never use faces, skin, hair, clothing or \
anyone's appearance as a clue."""


async def observe(image_path: str, ocr_text: str, candidates: list[str]) -> dict:
    """Ask the local VLM what places this photo. Returns the observation dict
    (text, language, driving_side, the clue strings, countries, place,
    candidates_ranked), or {} if the model twice failed to produce valid JSON.
    Raises VLMUnavailable when Ollama or the model can't be reached."""
    listed = "\n".join(f"{i}. {c}" for i, c in enumerate(candidates)) or "none"
    ask = (f"Text machine-read from the photo by OCR (may contain errors, use only what you can see):\n"
           f"{ocr_text.strip() or 'none'}\n\nCandidate places from an image-retrieval model (may all be wrong):\n{listed}")
    body = {"model": MODEL, "stream": False, "format": SCHEMA,
            "options": {"temperature": 0, "num_predict": MAX_TOKENS, "num_ctx": CONTEXT},
            "messages": [{"role": "system", "content": PROMPT},
                         {"role": "user", "content": ask, "images": [_image(image_path)]}]}
    raw = await _chat(body)
    return _clean(raw, len(candidates)) if raw else {}


DESCRIBE_PROMPT = """You help an investigator review a person's own public photos and videos. You are shown one \
photo, or a few frames of one short stretch of video in time order. Say what is visible first, then answer.

shows: one plain sentence of at most 20 words saying exactly what the picture shows and nothing more, like "A man \
carries a large box up a ramp". Name an activity only when a frame shows the person doing it: someone standing in \
a gym is "A man stands in a gym beside a weight rack", not "A man works out"; a man beside a loaded cart "stands beside \
a cart", not "pushes" it. Never name an event, a place or a purpose a frame doesn't show ("a competition", "a \
match", "at work"), and when there are several people say "several people" or "a group", not a number you can't \
count. Never say what it means, what the \
person can or cannot do, or anything about an injury, a claim or their health.
image: what kind of picture this is: "photo" (video frames count), "poster or advert", "cartoon or illustration", \
"screenshot or text", "collage" (several pictures in one, or a picture with a designed caption or logo over it), \
"toy or model" (figurines, clay or computer animation, video-game footage), or "old photo or artwork" \
(black-and-white or sepia historical photo or film, painting, engraving).
people: who is visible: "none", "adults", "children only" or "adults and children".
q1, q2, ...: for each question, "yes" if at least one frame clearly shows it, "no" if none does, "unclear" \
otherwise. Someone only standing near equipment, posing or watching is "no". Answer each question on its own: \
one picture can be "yes" for several.
text: readable vehicle registration plates, shop, street and venue signs and other words in the picture, copied \
exactly; an empty list if there are none.
looks: only when no child is visible: for an adult whose body or head is clearly visible, each tattoo you can see \
and where it is on the body ("a tattoo on the left forearm", "a rose tattoo on the right calf"), and their hair colour \
("dark brown hair", "shaved head"); an empty list if none is clearly visible.

Never estimate weights or loads. Never say who anyone is, and never guess a person's identity, health or other \
personal traits: write "a person", "a man", "a woman" or "a child"."""

# Words that interpret instead of describing (AGENTS.md, "What Hunt may say"): never in a description Hunt writes
INTERPRETS = re.compile(
    r"\b(?:(?:appears?|seems?|looks?) (?:to be )?(?:able|unable|capable|fine|healthy|unhurt|uninjured)|(?:is|are|was|were) (?:able|unable) to"
    r"|capable of|despite|although|even though|contradict\w*|inconsistent\w*|consistent with|violat\w*|fak(?:e|es|ed|ing)"
    r"|claimant|plaintiff|injur\w*|disabilit\w*|disabled|restrict(?:ion|ions|ed)|suggest\w*|impl(?:y|ies|ied|ying)"
    r"|prov(?:es|ing)|evidence|supposed(?:ly)?|allegedly|without (?:any )?(?:difficulty|pain|trouble|apparent \w+)"
    r"|with ease|effortlessly|no (?:visible |apparent )?(?:sign|signs) of)\b", re.I)
KEEP_ALIVE = "2m"  # a scan's calls come back to back; unload() frees the model at the end
GRID_TILE = 640  # px per tile when video stills share one image: Ollama resizes every image to the same size
FRAME_SIDE, PHOTO_SIDE = 448, 768  # px sent to an OpenAI-style server: a frame ~200 tokens, a photo ~600
MAX_FRAMES = 6
PEOPLE = ("none", "adults", "children only", "adults and children")
IMAGES = ("photo", "poster or advert", "cartoon or illustration", "screenshot or text", "collage", "toy or model",
          "old photo or artwork")


async def describe(frames: list[str], questions: dict[str, str], limits: str = "",
                   times: list[float] | None = None) -> dict:
    """What do these frames show (one photo, or up to MAX_FRAMES stills of one stretch of video)? One neutral
    sentence, the kind of picture, who is in it, an answer per question {key: what to look for}, and readable text.
    Returns {shows, image, people, child_visible, answers: {key: yes|no|unclear}, text: [...]}, or {} after two
    invalid answers. Raises VLMUnavailable like observe(). The sentence only describes: one that interprets
    (INTERPRETS) is asked for again, and cut at the offending word if it still does. `limits` is not shown to the
    model: what the person says they can't do has no place in a description of a picture."""
    keys = {f"q{i}": key for i, key in enumerate(questions, 1)}
    frames = frames if len(frames) <= MAX_FRAMES else [frames[round(i * (len(frames) - 1) / (MAX_FRAMES - 1))]
                                                       for i in range(MAX_FRAMES)]
    ask = "Questions:\n" + "\n".join(f"{q}: does it show {questions[key]}?" for q, key in keys.items())
    if len(frames) > 1:
        ask = f"{len(frames)} frames of one stretch of video, in time order" + \
              (f" (at {', '.join(f'{t:.0f} s' for t in times[:len(frames)])})" if times else "") + ".\n" + ask
    schema = {"type": "object",
              "properties": {"shows": _text, "image": {"enum": list(IMAGES)}, "people": {"enum": list(PEOPLE)},
                             **{q: {"enum": ["yes", "no", "unclear"]} for q in keys},
                             "text": {"type": "array", "items": _text, "maxItems": 8},
                             "looks": {"type": "array", "items": _text, "maxItems": 4}},
              "required": ["shows", "image", "people", *keys, "text", "looks"]}
    if HOST:  # every frame its own small picture
        side = PHOTO_SIDE if len(frames) == 1 else FRAME_SIDE
        images = [_image(f, side) for f in frames]
    else:  # Ollama sizes every picture alike: tile up to 4 stills into one
        images = [_image(frames[0]) if len(frames) == 1 else _grid(frames[:4])]
    body = {"model": MODEL, "stream": False, "format": schema, "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0, "num_predict": 140 + 8 * len(keys), "num_ctx": CONTEXT},
            "messages": [{"role": "system", "content": DESCRIBE_PROMPT},
                         {"role": "user", "content": ask, "images": images}]}
    raw = await _chat(body)
    if not raw:
        return {}
    if word := INTERPRETS.search(_str(raw.get("shows"))):  # asked once more, told why; the other answers stand
        body["messages"] += [{"role": "assistant", "content": json.dumps(raw)},
                             {"role": "user", "content": f'"{word[0]}" says what the picture means, not what it shows. Answer '
                                                         "again; in shows, only what is visible."}]
        again = await _chat(body)
        raw["shows"] = plain(_str((again or raw).get("shows")))
    people = raw.get("people") if raw.get("people") in PEOPLE else "adults"  # unknown: assume someone is there
    shows = re.sub(r"^(?:an? |the )?(?:photo|picture|image|frame|still)s? (?:of|shows|showing) ", "", _str(raw.get("shows")), flags=re.I)
    if ACTION.search(shows):  # an action is kept only when the picture plainly shows it happening
        shows = await _checked(body, shows, len(frames))
    return {"shows": (shows[:1].upper() + shows[1:])[:300], "image": raw.get("image") if raw.get("image") in IMAGES else "photo",
            "people": people, "child_visible": "children" in people,
            "answers": {key: raw.get(q) if raw.get(q) in ("yes", "no") else "unclear" for q, key in keys.items()},
            "text": [t.strip()[:80] for t in _list(raw.get("text")) if isinstance(t, str) and t.strip()][:8],
            "looks": [] if "children" in people else looks(_list(raw.get("looks")))}


def looks(said: list) -> list[dict]:
    """The describer's looks as [{kind: "tattoo"|"hair", what}]: a visible tattoo with where it is, the hair colour.
    Anything else, or anything that interprets, is dropped."""
    out = []
    for t in said:
        t = " ".join(str(t).split())[:80] if isinstance(t, str) else ""
        kind = "tattoo" if re.search(r"\btattoo", t, re.I) else "hair" if re.search(r"\b(hair|bald|shaved head)\b", t, re.I) else None
        if kind and not INTERPRETS.search(t) and not re.search(r"\b(no|without) (visible )?(tattoo|hair)", t, re.I):
            out.append({"kind": kind, "what": t[:1].lower() + t[1:]})
    return out


WEIGHT = re.compile(r"\s*\b(?:about |around |roughly )?\d+(?:[.,]\d+)?\s?(?:kg|kgs|kilo(?:gram)?s?|lbs?|pounds?)\b(?: of\b)?"
                    r"|\s*\b(?:very |quite |extremely )?(?:heavy|heavily loaded|weighty)\b(?=\s+\w)",  # "a heavy barbell": 3 of 174 eval sentences
                    re.I)


def plain_what(text: str) -> str:
    """The one cleaning every place that shows a hit's description uses (flags, leads, exports), the same the scan
    applies as it writes: guessed weights and "heavy" dropped (WEIGHT), interpreting words cut (plain). A quoted caption,
    words said in a video, or an undescribed pick's placeholder are left as they are: they're quotes, not descriptions."""
    text = (text or "").strip()
    if not text or re.match(r"(?i)caption:|said in the video|picked by the picture search", text) or text.endswith("not yet described"):
        return text
    return plain(WEIGHT.sub("", text).strip().rstrip(",;: "))  # "…barbell, about 100 kg" leaves no dangling comma


# Verbs that say something is being done, not where someone is: each one is checked against the picture before it is
# kept (8% of sentences overstated an action, "pushes a cart" for a man standing beside one: 2026-12-05).
ACTION = re.compile(r"\b(?:push|pull|lift|carr(?:y|ie)|hold|run|ride|drive|swing|throw|climb|paddle|play|chop|mow|dig|kick|hit|"
                    r"operate|paint|cook|load|swim|tackle|jump|work|perform|lift|haul|drag|shovel|sweep|repair|fix|build|"
                    r"dance|ski|surf|cycle|pedal|row|serve|catch|pour|cut|wash|mop|tow|unload|stack|move|walk|hike|jog|"
                    r"sprint|train|exercis|squat|press|deadlift|row|bend|kneel|crouch|reach|grab|wave)(?:s|es|ed|ing)?\b", re.I)


# An action stays only when both say so: P("yes, it is plainly happening") and P(the action sentence, against the
# same scene with no action) at or above this. On 60 graded photos (2026-12-05) each alone kept an overstated action
# (a man beside a cart "pushes" it: 0.90 and 0.67; "lifts a sign" from a bucket truck: 0.80 and 0.98); together none.
SURE_ACTION = 0.85


async def _yes(images: list, question: str, tokens=("yes", "y"), say: str = "one word: yes or no") -> float | None:
    """P("yes") for a one-word answer about these pictures, from the model's own token probabilities (one token: about
    a second on a loaded describer). None when no OpenAI-style server is set (Ollama) or none answers."""
    if not await pick():
        return None
    body = _openai({"messages": [{"role": "user", "content": f"{question} Answer with {say}.", "images": images}],
                    "options": {"num_predict": 1}, "format": {}})
    body.pop("response_format", None)
    body |= {"max_tokens": 1, "logprobs": True, "top_logprobs": 10}
    for host in dict.fromkeys([_next(), *_live, HOSTS[-1]]):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=5), trust_env=False) as client:
                r = await client.post(f"{host}/v1/chat/completions", json=body)
            if r.status_code != 200:
                continue
            top = r.json()["choices"][0]["logprobs"]["content"][0]["top_logprobs"]
            return sum(math.exp(t["logprob"]) for t in top if t["token"].strip().lower() in tokens)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            continue
    return None


async def _checked(body: dict, shows: str, frames: int) -> str:
    """The sentence's action kept only when the picture shows it happening, by two short checks on the
    same picture: is the action plainly happening (one token, its probability), and, against the same scene written
    with no action (who is there, where, what is beside them), which of the two does the picture show. Both must reach
    SURE_ACTION (a video: in at least two of its frames); otherwise the no-action sentence is kept."""
    images = [m for m in body["messages"] if m.get("role") == "user"][-1].get("images", [])
    two = " (it must show in at least two of these frames)" if frames > 1 else ""
    sure = await _yes(images, f'Is the action in this sentence plainly happening{two}, not just the person standing or posing '
                              f'next to the thing: "{shows}"?')
    if sure is None:  # nothing to ask with (Ollama): the sentence stands as the describer wrote it
        return shows
    redo = {k: v for k, v in body.items() if k not in ("messages", "format", "options")} | {
        "options": {"temperature": 0, "num_predict": 60, "num_ctx": CONTEXT},
        "format": {"type": "object", "properties": {"shows": _text}, "required": ["shows"]}}
    q = (f'Rewrite "{shows}" as one plain sentence of at most 20 words that says only who is there, where they are and '
         "what is next to them, with no action: e.g. \"A man stands beside a cart stacked with boxes on a city sidewalk.\"")
    new = await _chat(redo | {"messages": [{"role": "system", "content": "You describe pictures plainly. Reply only JSON."},
                                           {"role": "user", "content": q, "images": images}]})
    still = plain(_str((new or {}).get("shows")))
    if len(still.split()) < 4:
        return shows
    if sure < SURE_ACTION:
        return still
    p = await _yes(images, f'Which sentence says what this picture shows{two}?\nA: "{shows}"\nB: "{still}"\nPick A only if '
                           "the action in A is plainly happening (hands on the thing, the body in motion, the thing moving).",
                   ("a",), "one letter: A or B")
    return shows if p is not None and p >= SURE_ACTION else still


def plain(text: str) -> str:
    """A description with any interpreting part cut off: everything from the first INTERPRETS word on goes, and
    so does the whole sentence when what is left says nothing ("A man appears able to..." leaves no description)."""
    m = INTERPRETS.search(text)
    if not m:
        return text
    kept = re.sub(r"[\s,;:]+(?:and|but|while|who|which|that|as|is|are|was|were|with)?$", "", text[:m.start()].rstrip(" ,;:")).strip()
    return kept + "." if len(kept.split()) >= 4 and not kept.endswith(".") else kept if len(kept.split()) >= 4 else ""


SAYS_PROMPT = """You read one social-media caption for an investigator who needs to know what the writer did. For \
each question answer "yes" if the caption says the writer, or someone with them, did it, is doing it or is about to. \
Answer "no" if it is an advert, an invitation or advice to others, opening hours, news about other people, a quote \
or a joke, or simply doesn't say it. Answer "unclear" otherwise."""


async def says(caption: str, questions: dict[str, str]) -> dict:
    """Does this caption say the writer did these things ({key: what})? {key: yes|no|unclear}; {} after two
    invalid answers. Words only, no picture. Raises VLMUnavailable like observe()."""
    keys = {f"q{i}": key for i, key in enumerate(questions, 1)}
    ask = f"Caption: {caption[:1500]!r}\n\nQuestions:\n" + "\n".join(  # a question starting "?" is asked as written
        f"{q}: {questions[key][1:].strip()}" if questions[key].startswith("?") else
        f"{q}: does it say the writer did, is doing or is about to do this: {questions[key]}?" for q, key in keys.items())
    body = {"model": MODEL, "stream": False, "keep_alive": KEEP_ALIVE,
            "format": {"type": "object", "properties": {q: {"enum": ["yes", "no", "unclear"]} for q in keys},
                       "required": list(keys)},
            "options": {"temperature": 0, "num_predict": 20 + 8 * len(keys), "num_ctx": CONTEXT},
            "messages": [{"role": "system", "content": SAYS_PROMPT}, {"role": "user", "content": ask}]}
    raw = await _chat(body)
    return {key: raw.get(q) if raw.get(q) in ("yes", "no") else "unclear" for q, key in keys.items()} if raw else {}


async def transcribe(wav: bytes) -> tuple[str, list[list], str | None]:
    """What is said in this WAV, by whisper on the model server, in the language it is spoken in: (the words,
    [[seconds in, the words said from there], ...], the language); ("", [], None) when there is no server or it
    can't. A server that gives no times gives no list."""
    if not WHISPER_HOST:
        return "", [], None
    if not WHISPER_PINNED:
        await pick()
    pool = [WHISPER_PINNED] if WHISPER_PINNED else list(dict.fromkeys([*_ears, WHISPER_HOST]))
    _turn[0] += 1
    k = (_turn[0] - 1) % len(pool)
    order = pool[k:] + pool[:k]
    for host in order:
        if host != order[-1] and time.monotonic() - _deaf.get(host, -1e9) < PICK_EVERY:  # the last is always asked
            continue
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=5), trust_env=False) as client:
                r = await client.post(f"{host}/v1/audio/transcriptions", data={"model": WHISPER, "response_format": "verbose_json"},
                                      files={"file": ("audio.wav", wav, "audio/wav")})
            if r.status_code != 200:
                raise ValueError(r.status_code)
            said = r.json()
            return (str(said.get("text") or "").strip(),
                    # a line's text is kept as given, leading space and all: lines are cut mid-sentence, even mid-word, and join as they are
                    [[round(float(s["start"]), 1), str(s["text"])] for s in said.get("segments") or [] if str(s.get("text") or "").strip()],
                    str(said.get("language") or "").lower() or None)
        except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError):
            _deaf[host] = time.monotonic()
            if host in _ears:
                _ears.remove(host)
    return "", [], None


async def translate(lines: list[str]) -> list[str] | None:
    """These lines in English, one for one, for showing beside the original marked as a translation; None when
    the model is down or answers with the wrong number of lines. The original is what counts."""
    body = {"model": MODEL, "stream": False, "keep_alive": KEEP_ALIVE,
            "format": {"type": "object", "properties": {"english": {"type": "array", "items": _text}}, "required": ["english"]},
            "options": {"temperature": 0, "num_predict": 60 + 40 * len(lines), "num_ctx": CONTEXT},
            "messages": [{"role": "system", "content": "Translate each numbered line into plain English, one English line "
                                                       "per line, in the same order. Translate only: add nothing, leave nothing out."},
                         {"role": "user", "content": "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1))}]}
    try:
        raw = await _chat(body)
    except VLMUnavailable:
        return None
    out = [re.sub(r"^\d+\.\s*", "", _str(x)) for x in _list((raw or {}).get("english"))]
    return out if len(out) == len(lines) and all(out) else None


async def read(image_path: str) -> list[str]:
    """The words in a screenshot, read by the vision model: what Apple Vision does on a Mac, for Windows."""
    body = {"model": MODEL, "stream": False, "keep_alive": KEEP_ALIVE,
            "format": {"type": "object", "properties": {"text": {"type": "array", "items": _text, "maxItems": 60}},
                       "required": ["text"]},
            "options": {"temperature": 0, "num_predict": 600, "num_ctx": CONTEXT},
            "messages": [{"role": "system", "content": "Copy every legible line of text in the picture exactly, in "
                                                       "reading order, in its original language. Invent nothing."},
                         {"role": "user", "content": "The text:", "images": [_image(image_path)]}]}
    raw = await _chat(body) or {}
    return [t.strip() for t in _list(raw.get("text")) if isinstance(t, str) and t.strip()]


def _grid(paths: list[str]) -> str:
    """Up to 4 stills tiled 2x2 (2 side by side) into one JPEG: one image's cost instead of four."""
    ims = []
    for p in paths:
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((GRID_TILE, GRID_TILE))
            ims.append(im)
    w, h = max(i.width for i in ims), max(i.height for i in ims)
    cols, rows = (2, 1) if len(ims) <= 2 else (2, 2)
    sheet = Image.new("RGB", (cols * w, rows * h), "black")
    for k, im in enumerate(ims):
        sheet.paste(im, ((k % cols) * w, (k // cols) * h))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


async def unload():
    """Ask Ollama to drop the model from memory now, not after keep_alive runs out."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5), trust_env=False) as client:
            if await pick() and HOST != HOSTS[-1]:
                return  # a server of the describer's own keeps it loaded: only the shared one is asked to free its card
            if HOST:  # llama-swap's own route; a bare llama-server answers 404 and keeps its one model
                await client.post(f"{HOST}/api/models/unload/{MODEL}")
            else:
                await client.post(URL, json={"model": MODEL, "messages": [], "keep_alive": 0})
    except httpx.HTTPError:
        pass  # not running: nothing loaded


async def _caps(host: str) -> set[str]:
    """What this server serves, from its /v1/models: "describe" (HUNT_VLM), "whisper" (HUNT_WHISPER), and "up" when it
    answers at all within PICK_S seconds; empty when it doesn't."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(PICK_S), trust_env=False) as client:
            r = await client.get(f"{host}/v1/models")
        ids = {m.get("id") for m in r.json().get("data") or []} if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return set()
    if ids is None:
        return set()
    return {"up"} | {k for k, name in (("describe", MODEL), ("whisper", WHISPER)) if name in ids}


async def pick(again: bool = False) -> str:
    """The describer's server for now. With several given, every helper machine (all but the last, the shared server)
    that answers within PICK_S seconds is used for what it serves, the calls taking turns among them (_next); with no
    describer helper, the shared one. The choice stands for PICK_EVERY seconds (`again`: ask now), so a machine that is
    off costs one short wait, not one a call."""
    global HOST
    if len(HOSTS) > 1 and (again or time.monotonic() - _picked[0] > PICK_EVERY):
        caps = {h: await _caps(h) for h in HOSTS[:-1]}
        _live[:] = [h for h in caps if "describe" in caps[h]]
        _ears[:] = [h for h in caps if "whisper" in caps[h]]
        if _live:
            HOST = _live[0]
        elif await _caps(HOSTS[-1]):
            HOST = HOSTS[-1]
        _picked[0] = time.monotonic()
    return HOST


async def width(kind: str = "describe") -> int:
    """How many servers take `kind` calls ("describe" or "whisper") right now: a scan keeps its slots per server times
    this in flight, so three helpers get three times the work."""
    await pick()
    if kind == "whisper":
        return 1 if WHISPER_PINNED or not WHISPER_HOST else len(set(_ears) | {WHISPER_HOST})
    return max(1, len(_live))


def _next() -> str:
    """The server for this one call: the describer helpers in turn, else the chosen server."""
    if not _live:
        return HOST
    _rr[0] += 1
    return _live[_rr[0] % len(_live)]


def _drop(host: str) -> None:
    """A helper that failed a call or said it is busy: out of the describer's turns until the next pick()."""
    global HOST
    if host in _live:
        _live.remove(host)
    if host == HOST and len(HOSTS) > 1:
        HOST = _live[0] if _live else HOSTS[-1]


async def loaded(host: str = "") -> bool | None:
    """Is the describer in the model server's memory right now (loaded or loading)? None when there is no way to
    tell: Ollama, or a server that doesn't answer. llama-swap keeps one model of a group at a time, so another
    program asking for a different one swaps the describer out under a running scan. `host`: that server, not HOST."""
    if not await pick():
        return None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5, connect=3), trust_env=False) as client:
            r = await client.get(f"{host or HOST}/running")
        return any(m.get("model") == MODEL and m.get("state") in ("ready", "starting") for m in r.json().get("running") or [])
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


async def cold() -> list[str]:
    """The describer servers in use that don't have it loaded or loading: the first call there waits for the load
    (9 to 26 s on the office PCs, which unload after an idle hour)."""
    await pick()
    return [h for h in (_live or [HOST] if HOST else []) if await loaded(h) is False]


async def warm() -> bool:
    """Have the describer loaded before the first picture needs it (a cold load is several seconds): one tiny question
    to each describer helper at once (calls take turns, so each gets one). False when none is there."""
    await pick()
    got = await asyncio.gather(*(says("ready", {"ready": "?Answer yes."}) for _ in range(max(1, len(_live)))),
                               return_exceptions=True)
    return any(not isinstance(g, BaseException) for g in got)


async def chat(body: dict) -> tuple[dict | None, str]:
    """A text-only question in Ollama's shape: (answer, the model that gave it). Her other computer when one is set,
    and then never this Mac; this Mac's model otherwise."""
    if not CHAT_HOST:
        return await _chat(body), MODEL
    ask = {"model": CHAT_MODEL, "messages": body["messages"], "temperature": 0, "max_tokens": body.get("options", {}).get("num_predict", 400),
           "chat_template_kwargs": {"enable_thinking": False},
           "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": body["format"]}}}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=5), trust_env=False) as client:
            r = await client.post(f"{CHAT_HOST}/v1/chat/completions", json=ask)
        raw = json.loads(r.json()["choices"][0]["message"]["content"]) if r.status_code == 200 else None
    except httpx.HTTPError as e:
        raise VLMUnavailable(f"the model computer at {CHAT_HOST} isn't answering (asleep or off the network?)") from e
    except (ValueError, KeyError, TypeError, IndexError):
        raw = None
    if r.status_code != 200:
        raise VLMUnavailable(f"the model computer answered {r.status_code}: {r.text[:200]}")
    return (raw if isinstance(raw, dict) else None), CHAT_MODEL


def _openai(body: dict) -> dict:
    """An Ollama-shaped request as the OpenAI API wants it: pictures as data URLs, the schema as response_format,
    thinking off (Qwen's template)."""
    messages = [{"role": m["role"], "content": m["content"] if not m.get("images") else
                 [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{i}"}} for i in m["images"]]
                 + [{"type": "text", "text": m["content"]}]} for m in body["messages"]]
    return {"model": MODEL, "messages": messages, "temperature": 0,
            "max_tokens": 2 * body["options"]["num_predict"],  # llama.cpp's JSON is indented: the same answer, more tokens
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": body["format"]}}}


class _Busy(Exception):
    """This server can't take the call now (gone, timed out, 429 or 503): the next one may."""


async def _chat(body: dict, url: str = URL) -> dict | None:
    """The model's JSON answer as a dict, None after two invalid answers (one retry). With helpers, a helper that is
    gone, too slow or busy is dropped (_drop) and the call goes to the next helper, then the shared server: a scan
    never fails because a helper stepped aside mid-run."""
    if not await pick():
        try:
            return await _ask(url, body, "Ollama")
        except _Busy as e:
            raise VLMUnavailable(f"{e}; start it with `ollama serve`") from e
    body = _openai(body)
    order = list(dict.fromkeys([_next(), *_live, HOSTS[-1]]))
    for host in order:
        try:
            return await _ask(f"{host}/v1/chat/completions", body, host)
        except (_Busy, VLMUnavailable) as e:  # a helper that can't, for any reason, hands the call on
            if host == order[-1]:
                raise e if isinstance(e, VLMUnavailable) else VLMUnavailable(str(e)) from e
            _drop(host)
    return None


async def _ask(url: str, body: dict, where: str) -> dict | None:
    async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=5), trust_env=False) as client:
        for _ in range(2):
            try:
                r = await client.post(url, json=body)
            except httpx.TimeoutException as e:
                raise _Busy(f"{MODEL} gave no answer within {TIMEOUT}s at {where}") from e
            except httpx.HTTPError as e:
                raise _Busy(f"the vision model isn't reachable at {url}") from e
            if r.status_code in (429, 503):
                raise _Busy(f"{where} is busy ({r.status_code})")
            if r.status_code == 404:
                raise VLMUnavailable(f"model {MODEL} isn't there" + ("" if HOST else f"; run `ollama pull {MODEL}`"))
            if r.status_code != 200:  # unset HUNT_VLM_HOST is the usual cause off the service (a pc-run script, 2026-12-05)
                raise VLMUnavailable(f"{where} answered {r.status_code}: {r.text[:200]}" + ("" if HOST else
                                     " (HUNT_VLM_HOST isn't set, so Hunt asked Ollama on this machine)"))
            try:
                reply = r.json()
                raw = json.loads(reply["choices"][0]["message"]["content"] if HOST else reply["message"]["content"])
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            if isinstance(raw, dict):
                return raw
    return None


def _image(path: str, side: int = MAX_SIDE) -> str:
    im = ImageOps.exif_transpose(Image.open(path))  # phone photos are often stored sideways
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


def _str(v) -> str:
    return v.strip() if isinstance(v, str) and v.strip() else "unknown"


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _clean(raw: dict, n: int) -> dict:
    """Coerce the model's JSON to the contract, dropping what can't be right."""
    countries = []
    for c in _list(raw.get("countries")):
        code = _str(c.get("code")).lower() if isinstance(c, dict) else ""
        code = ALIASES.get(code, code)
        if code in COUNTRIES and code not in {x["code"] for x in countries}:
            countries.append({"code": code, "why": _str(c.get("why"))[:200]})
    ranked = []
    for i in _list(raw.get("candidates_ranked")):
        if type(i) is int and 0 <= i < n and i not in ranked:
            ranked.append(i)
    language = _str(raw.get("language")).lower()
    place = _str(raw.get("place"))
    return {
        "text": [t.strip() for t in _list(raw.get("text")) if isinstance(t, str) and t.strip()][:20],
        "language": language if re.fullmatch(r"[a-z]{2}", language) else "unknown",
        "driving_side": raw.get("driving_side") if raw.get("driving_side") in ("left", "right") else "unknown",
        **{k: _str(raw.get(k)) for k in CLUES},
        "countries": countries[:3],
        "place": None if place.lower() in ("unknown", "null", "none") else place,
        "candidates_ranked": ranked,
    }


VEHICLE = {"type": "object", "properties": {
    "vehicle": {"enum": ["yes", "no"]},
    "box": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
    "type": {"type": "string", "maxLength": 60}, "colour": {"type": "string", "maxLength": 40},
    "make_model": {"type": "string", "maxLength": 60}, "marks": {"type": "string", "maxLength": 160},
    "plate": {"type": "string", "maxLength": 20}},
    "required": ["vehicle", "box", "type", "colour", "make_model", "marks", "plate"]}


async def vehicle(path: str) -> dict | None:
    """The main vehicle in a picture (car, truck, motorcycle, van, boat ...): {box [x0, y0, x1, y1] in 0-1000, type,
    colour, make_model (only from a badge or a plainly known shape, else ''), marks, plate (only if readable)}, or None
    when the describer sees none. Describe-only: what is visible."""
    ask = ("Is there a vehicle (car, pickup truck, SUV, van, motorcycle, scooter, boat, RV) in this picture? If yes, for "
           "the largest one: its bounding box as [x0, y0, x1, y1] in 0-1000 coordinates of the image, its type, colour, "
           "make and model only if a badge or the shape plainly shows it (else ''), distinctive marks (stickers, damage, "
           "custom parts, a roof rack, panel colours), and the plate's characters only if readable (else ''). Describe "
           "only what is visible.")
    body = {"model": MODEL, "stream": False, "format": VEHICLE, "options": {"temperature": 0, "num_predict": 200, "num_ctx": CONTEXT},
            "messages": [{"role": "user", "content": ask, "images": [_image(path, 1024)]}]}
    got = await _chat(body)
    if not got or got.get("vehicle") != "yes" or not isinstance(got.get("box"), list) or len(got["box"]) != 4:
        return None
    x0, y0, x1, y1 = (max(0, min(1000, int(v))) for v in got["box"])
    if x1 - x0 < 30 or y1 - y0 < 30:
        return None
    return {k: str(got.get(k) or "").strip() for k in ("type", "colour", "make_model", "marks", "plate")} | {"box": [x0, y0, x1, y1]}
