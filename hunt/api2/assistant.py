"""The assistant: she talks or types to Hunt from any screen (hunt/static/v2/parts/assistant.js).

POST /api2/assistant {text, slug?} → {intent, say, ...}. It only steers what Hunt already does:
- "search"  she described someone: {description} is put on the Ask screen. It never starts a search by itself: she says "go"
            or presses Investigate.
- "ask"     a question about the open case: answered from the case's facts alone, cited (askchat.answer).
- "show"    {show: photos|accounts|records|report|live} of the open case.
- "open"    {slug} of the case she named.
- "chat"    anything else: a short reply.
"Show" and "open" are read by patterns, at once. The rest goes to the text model (vlm.chat: her other computer when
HUNT_CHAT_HOST is set, else this Mac); with no model at all, the words are a question when a case is open and a
description when none is.

Her voice is heard and Hunt's is spoken by that same computer (its OpenAI-style whisper and speech models), so there
is no voice without HUNT_CHAT_HOST: GET /api2/assistant says so, and typing still works.
- GET  /api2/assistant         {voice: bool}; also wakes the text model there, which takes a minute or two from cold.
- POST /api2/assistant/listen  {wav: base64 of what she said} → {text}.
- POST /api2/assistant/speak   {text} → an MP3.
"""

import asyncio
import base64
import os
import re

import httpx
from starlette.responses import Response

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import askchat
from .. import vlm
from ..app import _body
from ..case import Case, all_cases

MAX_TEXT = 600
MAX_AUDIO = 8 << 20  # a minute of 16 kHz speech is 2 MB
HEAR, SPEAK, VOICE = (os.environ.get(k, d) for k, d in (("HUNT_HEAR_MODEL", "whisper"), ("HUNT_SPEAK_MODEL", "brain-voice"), ("HUNT_VOICE", "af_heart")))
SHOWS = {"photos": r"photos?|pictures?|pics?|images?|videos?|media|evidence|flags?", "accounts": r"accounts?|profiles?|socials?",
         "records": r"records?|courts?|licen[cs]es?", "report": r"report", "live": r"search progress|live|sources"}
SHOW = re.compile(r"^(?:please\s+)?(?:show(?: me)?|pull up|bring up|display|open|let me see|go to)\b.*?\b(" + "|".join(SHOWS.values()) + r")\b", re.I)
OPEN = re.compile(r"^(?:please\s+)?(?:open|pull up|bring up|go to|switch to|load)\s+(?:the\s+)?(?:case\s+(?:on|for|of)?\s*)?(.+?)(?:'s)?(?:\s+case)?[.!?]*$", re.I)
# plainly a question about the open case: answered straight away, without first asking the model what she meant
QUESTION = re.compile(r"\?\s*$|^(?:who|what|where|when|which|why|how|is|are|was|were|does|do|did|has|have|any|tell me|list|summari[sz]e)\b", re.I)
SAID = {"photos": "Here's what Hunt has saved.", "accounts": "Here are the accounts.", "records": "Here are the public records.",
        "report": "Here's the report.", "live": "Here's the search."}
PROMPT = (
    "You are Hunt's assistant for a licensed investigator. Decide what her words ask for and reply as JSON "
    "{\"intent\": ..., \"say\": ..., \"description\": ..., \"question\": ...}.\n"
    "- intent \"search\": she describes a person to look for. description = their details in one line, comma separated, "
    "using only what she said (name, age or birth date, town, handles, email, phone, employer). Never add anything.\n"
    "- intent \"ask\": she asks something about the person in the open case. question = her question, cleaned up.\n"
    "- intent \"chat\": anything else. say = one short plain sentence in reply. You can't look anything up yourself.\n"
    "Open case: {case}. say is always one short sentence, spoken aloud. In say, describe only what was found, never "
    "interpret; call any account \"one possible account\", never theirs; never use confirmed, verified, proves, contradicts, "
    "violates, fake, fraud or \"able to\"; give every date with its year.")
SCHEMA = {"type": "object", "properties": {"intent": {"type": "string", "enum": ["search", "ask", "chat"]}, "say": {"type": "string"},
                                           "description": {"type": "string"}, "question": {"type": "string"}}, "required": ["intent", "say"]}


def quick(text: str, open_case: bool, cases: list[tuple[str, str]]) -> dict | None:
    """What the patterns can answer without a model: show a part of the open case, or open a case she named.
    `cases` is [(slug, label)]."""
    if open_case and (m := SHOW.match(text)):
        show = next(k for k, pat in SHOWS.items() if re.fullmatch(pat, m[1], re.I))
        return {"intent": "show", "show": show, "say": SAID[show]}
    if m := OPEN.match(text):
        want = m[1].strip().lower()
        if hit := next(((s, label) for s, label in cases if want and (want == label.lower() or want in label.lower())), None):
            return {"intent": "open", "slug": hit[0], "say": f"Opening {hit[1]}."}
    return None


async def talk(req: Request):
    b = await _body(req)
    text = " ".join(str(b.get("text") or "").split())
    if not text or len(text) > MAX_TEXT:
        raise HTTPException(400, f"send text of up to {MAX_TEXT} characters")
    c = None
    if b.get("slug"):
        try:
            c = Case.open(str(b["slug"]))
        except LookupError:
            raise HTTPException(404, "no such case")
    cases = [(s, Case.open(s).details()["label"]) for s in all_cases()]
    if out := quick(text, bool(c), cases):
        return JSONResponse(out)
    label = c.details()["label"] if c else ""
    try:
        raw, model = ({"intent": "ask"}, None) if c and QUESTION.search(text) else await vlm.chat({"model": vlm.MODEL, "stream": False, "format": SCHEMA, "keep_alive": "10m", "think": False,
                                     "options": {"temperature": 0, "num_predict": 200, "num_ctx": 2048},
                                     "messages": [{"role": "system", "content": PROMPT.replace("{case}", label or "none")},
                                                  {"role": "user", "content": text}]})
    except vlm.VLMUnavailable:
        raw, model = None, None
    raw = raw or {"intent": "ask" if c else "search"}  # no model: a question when a case is open, a description when none is
    intent = raw.get("intent") if raw.get("intent") in ("search", "ask", "chat") else "chat"
    if intent == "ask" and not c:
        return JSONResponse({"intent": "chat", "say": "Open a case first, then ask me about them.", "model": model})
    if intent == "ask":
        try:
            a = await askchat.answer(c, str(raw.get("question") or text)[:MAX_TEXT])
        except vlm.VLMUnavailable as e:
            raise HTTPException(503, f"no model is available to answer: {e}")
        return JSONResponse({"intent": "ask", "say": re.sub(r"\s*\[F\d+(?:,\s*F\d+)*\]", "", a["answer"]), **a})
    if intent == "search":
        # her own words when the model gave none, or said more than she did
        said = str(raw.get("description") or "").strip()
        description = said if said and all(w.lower() in text.lower() for w in re.findall(r"[\w@.+-]{3,}", said)) else text
        return JSONResponse({"intent": "search", "description": description, "model": model,
                             "say": "I've filled that in. Say go when you're ready."})
    return JSONResponse({"intent": "chat", "say": str(raw.get("say") or "Tell me who you're looking for.")[:400], "model": model})


async def _pc(path: str, timeout: float = 60, **kw) -> httpx.Response:
    if not vlm.CHAT_HOST:
        raise HTTPException(503, "voice needs the model computer: start Hunt with HUNT_CHAT_HOST set")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5), trust_env=False) as client:
            r = await client.post(f"{vlm.CHAT_HOST}{path}", **kw)
    except httpx.HTTPError:
        raise HTTPException(503, "the model computer isn't answering (asleep or off the network?)")
    if r.status_code != 200:
        raise HTTPException(502, f"the model computer answered {r.status_code}")
    return r


async def status(req: Request):
    if vlm.CHAT_HOST:  # load the text model now, so her first words aren't a two-minute wait
        async def wake():
            try:
                await _pc("/v1/chat/completions", 240, json={"model": vlm.CHAT_MODEL, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]})
            except HTTPException:
                pass
        req.app.state.assistant_wake = asyncio.create_task(wake())  # kept, so it isn't collected mid-flight
    return JSONResponse({"voice": bool(vlm.CHAT_HOST)})


async def listen(req: Request):
    try:
        audio = base64.b64decode(str((await _body(req)).get("wav") or ""), validate=True)  # JSON, like every write (Guard)
    except ValueError:
        audio = b""
    if not audio or len(audio) > MAX_AUDIO:
        raise HTTPException(400, "send a WAV recording of up to a minute")
    r = await _pc("/v1/audio/transcriptions", files={"file": ("said.wav", audio, "audio/wav")}, data={"model": HEAR, "response_format": "json"})
    text = " ".join(str(r.json().get("text") or "").split())
    return JSONResponse({"text": "" if re.fullmatch(r"[\[(].*[\])]", text) else text})  # "[BLANK_AUDIO]", "(silence)"


async def speak(req: Request):
    text = " ".join(str((await _body(req)).get("text") or "").split())[:MAX_TEXT]
    if not text:
        raise HTTPException(400, "send text")
    r = await _pc("/v1/audio/speech", json={"model": SPEAK, "input": text, "voice": VOICE, "response_format": "mp3"})
    return Response(r.content, media_type="audio/mpeg")


ROUTES = [Route("/api2/assistant", status), Route("/api2/assistant", talk, methods=["POST"]),
          Route("/api2/assistant/listen", listen, methods=["POST"]), Route("/api2/assistant/speak", speak, methods=["POST"])]
