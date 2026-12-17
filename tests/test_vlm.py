"""Offline self-check for hunt/vlm.py: Ollama is stubbed, no model runs. Run: uv run python test_vlm.py"""

import asyncio
import atexit
import json
import os
import tempfile

import httpx
from PIL import Image

from hunt import vlm

photo = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
atexit.register(os.unlink, photo)  # nothing is left on the disk
Image.new("RGBA", (2000, 100), "blue").save(photo)
calls = []
real_init = httpx.AsyncClient.__init__


def stub(*replies):
    """Make Ollama answer with these message contents (or a callable raising/returning a Response), in turn."""
    def handler(request):
        calls.append(json.loads(request.content))
        r = replies[min(len(calls), len(replies)) - 1]
        return r(request) if callable(r) else httpx.Response(200, json={"message": {"content": r}})
    httpx.AsyncClient.__init__ = lambda self, **kw: real_init(self, transport=httpx.MockTransport(handler), **kw)
    calls.clear()


def observe(candidates=("Kyoto, Japan", "Osaka, Japan")):
    return asyncio.run(vlm.observe(photo, "Shinjuku 新宿", list(candidates)))


answer = {
    "scene": "a blue road sign", "text": [" 新宿 ", "Shinjuku", "", 7], "language": "JA", "signs": "blue direction sign",
    "road_markings": "", "driving_side": "sideways", "plates": None, "poles_bollards": "unknown", "architecture": "x",
    "vegetation_terrain": "x", "sun_shadows": "x",
    "countries": [{"code": "JP", "why": "Japanese kanji on a blue sign"}, {"code": "zz", "why": "made up"},
                  {"code": "jp", "why": "duplicate"}, {"code": "UK", "why": "alias"}, "kr", {"code": "kr", "why": "a"},
                  {"code": "cn", "why": "fourth valid one"}],
    "place": "Shinjuku, Tokyo, Japan", "candidates_ranked": [1, 5, -1, 1, True, "0", 0],
}

# Parsing and validation against the contract
stub(json.dumps(answer))
obs = observe()
assert obs["text"] == ["新宿", "Shinjuku"], obs["text"]
assert obs["language"] == "ja" and obs["driving_side"] == "unknown" and obs["signs"] == "blue direction sign"
assert obs["road_markings"] == "unknown" and obs["plates"] == "unknown"
assert [c["code"] for c in obs["countries"]] == ["jp", "gb", "kr"], obs["countries"]  # bad code dropped, ≤3
assert obs["countries"][0]["why"] == "Japanese kanji on a blue sign"
assert obs["candidates_ranked"] == [1, 0], obs["candidates_ranked"]  # out-of-range, dupes, bools, strings dropped
assert obs["place"] == "Shinjuku, Tokyo, Japan"
assert set(obs) == {"text", "language", "driving_side", "road_markings", "plates", "signs", "poles_bollards",
                    "architecture", "vegetation_terrain", "sun_shadows", "countries", "place", "candidates_ranked"}

# What was sent: the schema, temperature 0, a downscaled image, OCR marked as machine-read, indexed candidates
sent = calls[0]
assert sent["format"] == vlm.SCHEMA and sent["options"]["temperature"] == 0 and sent["stream"] is False
user = sent["messages"][1]
assert "machine-read" in user["content"] and "1. Osaka, Japan" in user["content"]
assert len(user["images"]) == 1 and len(user["images"][0]) < 200_000

# "unknown" place → None; no candidates → nothing ranked
stub(json.dumps({**answer, "place": "unknown"}))
obs = observe(candidates=())
assert obs["place"] is None and obs["candidates_ranked"] == []

# Invalid JSON: retried once, then {}
stub("{not json", '["a list"]')
assert observe() == {} and len(calls) == 2
stub("{truncated", json.dumps(answer))
assert observe()["countries"][0]["code"] == "jp" and len(calls) == 2

# Ollama down, model missing, too slow: one exception type
for fail in (lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
             lambda r: httpx.Response(404, json={"error": "model 'qwen3-vl:4b' not found"}),
             lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow"))):
    stub(fail)
    try:
        observe()
        raise AssertionError("expected VLMUnavailable")
    except vlm.VLMUnavailable:
        pass

# describe(): the sentence only says what the picture shows. One that interprets is asked for again, told why
good = json.dumps({"shows": "A man lifts a barbell in a gym.", "image": "photo", "people": "adults", "q1": "yes", "text": []})
bad = json.dumps({"shows": "A man lifts a barbell despite his injury.", "image": "photo", "people": "adults", "q1": "yes", "text": []})
stub(bad, good)
d = asyncio.run(vlm.describe([photo], {"lifting": "a person lifting something"}, limits="no lifting over 10 lb"))
assert d["shows"] == "A man lifts a barbell in a gym." and d["answers"] == {"lifting": "yes"} and len(calls) == 2, d
assert "despite" in calls[1]["messages"][-1]["content"] and calls[1]["messages"][-2]["role"] == "assistant"
assert not any("10 lb" in json.dumps(c) for c in calls)  # what they say they can't do is never shown to the describer
assert "never say what it means" in vlm.DESCRIBE_PROMPT.lower()
stub(bad, bad)  # ...and if it interprets again, the sentence is cut at that word
assert asyncio.run(vlm.describe([photo], {"lifting": "a person lifting something"}))["shows"] == "A man lifts a barbell."
stub(good)
assert asyncio.run(vlm.describe([photo], {"lifting": "a person lifting something"}))["shows"] == "A man lifts a barbell in a gym." and len(calls) == 1
stub(json.dumps({"shows": "A photo of boys playing soccer in a park.", "image": "photo", "people": "children only", "q1": "no", "text": []}))
assert asyncio.run(vlm.describe([photo], {"lifting": "x"}))["shows"] == "Boys playing soccer in a park."  # what it shows, not "a photo of"
for said, kept in (("A woman runs on a beach, which contradicts her claim", "A woman runs on a beach."),
                   ("A man stands in a gym, suggesting he works out regularly", "A man stands in a gym."),
                   ("The claimant is exercising despite his injury", ""), ("A man appears able to lift heavy boxes", ""),
                   ("A man carries a large box up a ramp.", "A man carries a large box up a ramp."),
                   ("A man appears to be carrying a box", "A man appears to be carrying a box")):  # unsure of what is seen: allowed
    assert vlm.plain(said) == kept, (said, vlm.plain(said))

print("ok")
