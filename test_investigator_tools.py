"""The investigator's own tools: one named source (`ask`), its own web query (`web`), and the training log.
Offline: the web search and the fan-out are stubbed."""
import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_OFFLINE"] = "1"

from hunt import board, demo, detective, ids, search, trainlog  # noqa: E402

case = demo.build(reset=True)
payload, _ = detective.plan_payload(case, search.build(case))
g = lambda tool, value: detective.grounded({"tool": tool, "value": value}, payload)  # noqa: E731
assert g("web", "Dorian Vell obituary Phoenix") is None and g("web", "Dorian Vell boat watercraft vessel") is None  # any angle
assert g("web", "obituary wedding") and g("web", "Zed Quux court")  # an angle alone, or a name that isn't on the board
assert g("ask", "voter: Dorian Vell") is None and g("ask", "gravatar: dorian.vell@example.com") is None
assert "takes email" in g("ask", "gravatar: Dorian Vell") and "no source" in g("ask", "nosuch: x")
assert g("search", "Dorian Vell") == "already searched"            # everywhere again is still refused
assert "voter [name]" in detective.plan_prompt() and {"ask", "web"} <= set(detective.TOOLS)
print("ok ask and web are grounded: real sources, facts from the board")

asked = []


async def fan_out(case_, seeds, emit, soft=None, only=None, fronts=True):
    asked.append(([s.value for s in seeds], only))
search.fan_out = fan_out  # noqa: E305
asyncio.run(detective._ask(case, "voter: Dorian Vell", lambda e: None))
assert asked == [(["Dorian Vell"], {"voter"})], asked
print("ok ask runs one source")


async def web_rows(queries):
    return [{"searchQuery": {"term": queries[0]}, "organicResults": [
        {"url": "https://www.instagram.com/dorian.vell.hauls/", "title": "Dorian Vell (@dorian.vell.hauls)", "description": "Phoenix movers"},
        {"url": "https://www.instagram.com/someone_else/", "title": "Someone Else", "description": "unrelated"},
        {"url": "https://news.example/obits/vell", "title": "Obituary", "description": "survived by her son Dorian Vell of Phoenix"},
        {"url": "https://news.example/other", "title": "Other", "description": "nothing about them"}]}]
ids.web_rows = web_rows  # noqa: E305
assert asyncio.run(detective._web(case, "Dorian Vell obituary Phoenix", lambda e: None)) == 2
urls = {r["url"] for r in case.rows("select url from findings")}
assert "https://www.instagram.com/dorian.vell.hauls" in {u.rstrip("/") for u in urls} and not any("someone_else" in u for u in urls)
b = board.build(case)
assert [x["url"] for x in b["web_leads"]] == ["https://news.example/obits/vell"], b.get("web_leads")
p2, _ = detective.plan_payload(case, search.build(case))
assert detective.grounded({"tool": "read", "value": "https://news.example/obits/vell"}, p2) is None  # the lead can be read next
assert asyncio.run(detective._web(case, "Dorian Vell obituary Phoenix", lambda e: None)) == 0          # nothing twice
print("ok web keeps the profiles and pages that name them, and the page can be read next")

trainlog.keep("plan", "m", payload, {"moves": []}, {"entered_set": 1}, case.name)
assert trainlog.count() == {"lines": 1, "paid": 1} and json.loads(trainlog.path().read_text().splitlines()[0])["kind"] == "plan"
print("ok decisions are kept for training")
assert trainlog.forget(case.name) == 1 and trainlog.count()["lines"] == 0  # a deleted case's lines go with it
print("ok a deleted case leaves nothing in the training log")
