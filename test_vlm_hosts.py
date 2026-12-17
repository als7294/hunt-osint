"""Offline self-check for the describer's choice of server (hunt/vlm.py pick()): with two given, the first that
answers within two seconds is used and the other is the fallback; speech goes there too, the shared one as fallback; a server of the
describer's own is never asked to unload it. No server, no model. Run: uv run python test_vlm_hosts.py
"""

import asyncio
import atexit
import os
import shutil
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
OWN, SHARED = "http://describer.invalid:8091", "http://127.0.0.1:8090"
os.environ["HUNT_VLM_HOST"], os.environ["HUNT_VLM"] = f"{OWN}/, {SHARED}", "hunt-describer"
os.environ.pop("HUNT_WHISPER_HOST", None)

import httpx

from hunt import vlm

assert vlm.HOSTS == [OWN, SHARED] and vlm.HOST == OWN and vlm.WHISPER_HOST == SHARED  # speech falls back to the shared server
up, asked = {OWN: True, SHARED: True}, []


async def answers(host):
    asked.append(host)
    return {"up", "describe", "whisper"} if up[host] else set()
real_caps, vlm._caps = vlm._caps, answers

assert asyncio.run(vlm.pick()) == OWN and asked == [OWN]  # its own card answers: used, the shared one not even asked
assert asyncio.run(vlm.pick()) == OWN and asked == [OWN]  # the choice stands for a while: no question a call
up[OWN] = False
assert asyncio.run(vlm.pick()) == OWN  # ...so a machine that just went off is still the choice until asked again
assert asyncio.run(vlm.pick(again=True)) == SHARED and asked == [OWN, OWN, SHARED]  # asked again: the shared one takes over
up[OWN] = True
vlm._picked[0] = 0.0  # the choice has run out: its own card is back, and is used again
assert asyncio.run(vlm.pick()) == OWN

# A call that finds its server gone moves to the next one and gets its answer there
posted = []


class Client:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, **k):
        posted.append(url)
        if url.startswith(OWN):
            raise httpx.ConnectError("gone")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"q1": "yes"}'}}]}) if "/v1/chat" in url else httpx.Response(200)

    async def get(self, url, **k):
        return httpx.Response(200, json={"running": [{"model": "hunt-describer", "state": "ready"}]})
real_client, vlm.httpx.AsyncClient = vlm.httpx.AsyncClient, Client
up[OWN] = False  # it answers no more, though it is still the choice
assert asyncio.run(vlm.says("I lifted a couch today", {"lifting": "lifting something heavy"})) == {"lifting": "yes"}
assert posted == [f"{OWN}/v1/chat/completions", f"{SHARED}/v1/chat/completions"] and vlm.HOST == SHARED, posted

# Freeing the card at the end of a scan: only the shared server is asked; the describer's own keeps it loaded
posted.clear()
asyncio.run(vlm.unload())
assert posted == [f"{SHARED}/api/models/unload/hunt-describer"], posted
up[OWN] = True
vlm._picked[0] = 0.0
posted.clear()
asyncio.run(vlm.unload())
assert vlm.HOST == OWN and posted == [], posted
assert asyncio.run(vlm.loaded()) is True

# Speech: whisper-server hears one file at a time, so calls take turns between the describer's own server (EditingBox
# serves whisper too) and the shared one; each falls back to the other, and a server that couldn't is passed over a while
deaf = set()


class Ears(Client):
    async def post(self, url, json=None, **k):
        posted.append(url)
        if any(url.startswith(h) for h in deaf):
            return httpx.Response(404)
        return httpx.Response(200, json={"text": " my back hurts", "language": "en", "segments": [{"start": 1.04, "text": " my back hurts"}]})
vlm.httpx.AsyncClient = Ears
vlm._turn[0], T = 0, "/v1/audio/transcriptions"
heard = lambda: (posted.clear(), asyncio.run(vlm.transcribe(b"wav")), list(posted))[1:]  # noqa: E731
assert heard() == (("my back hurts", [[1.0, " my back hurts"]], "en"), [OWN + T])
assert heard()[1] == [SHARED + T]  # the next call goes to the other one first: two at once, one each
deaf.add(OWN)
assert heard() == (("my back hurts", [[1.0, " my back hurts"]], "en"), [OWN + T, SHARED + T])  # can't: the other one answers
assert heard()[1] == [SHARED + T]
assert heard()[1] == [SHARED + T]  # its turn, but it couldn't a moment ago: passed over
deaf.add(SHARED)
assert heard() == (("", [], None), [SHARED + T])  # nobody can: nothing heard (the helper that couldn't is out till the next pick)
vlm.httpx.AsyncClient = real_client
print("ok")

# Two helper machines answering: the calls take turns between them, so both cards work at once
vlm._live[:] = ["http://helper-a:8091", "http://helper-b:8091"]
assert {vlm._next() for _ in range(4)} == {"http://helper-a:8091", "http://helper-b:8091"}
vlm._live[:] = []
print("ok")

# Real servers on this machine: a describe-only helper, a second one that dies mid-run, a whisper-only helper and the
# shared server (both). Describe calls go only to describers, speech only to whisper; a dying or busy helper drops out
# and its call is answered elsewhere; nothing fails.
import json as _json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

hits, mode, ready = {}, {}, set()  # server name -> its calls; -> None (fine) or a status it answers instead; describer loaded


def server(name, models):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body):
            data = _json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/running":
                return self._send(200, {"running": [{"model": "hunt-describer", "state": "ready"}] if name in ready else []})
            self._send(200, {"data": [{"id": m} for m in models]})

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            hits.setdefault(name, []).append(self.path)
            if mode.get(name):
                return self._send(mode[name], {"error": "busy"})
            ready.add(name)  # a call loads the model
            if self.path.endswith("/transcriptions"):
                return self._send(200, {"text": "hi", "language": "en", "segments": []})
            self._send(200, {"choices": [{"message": {"content": '{"q1": "yes"}'}}]})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


(d1, D1), (d2, D2), (w, W), (sh, S) = (server("d1", ["hunt-describer"]), server("d2", ["hunt-describer"]),
                                       server("w", ["whisper"]), server("s", ["hunt-describer", "whisper"]))
names = {D1: "d1", D2: "d2", W: "w", S: "s"}
vlm._caps, vlm.HOSTS[:], vlm.WHISPER_HOST, vlm.WHISPER = real_caps, [D1, D2, W, S], S, "whisper"
vlm._deaf.clear()


async def _all(make, n):
    return await asyncio.gather(*(make() for _ in range(n)))
says = lambda n: asyncio.run(_all(lambda: vlm.says("I lifted a couch", {"l": "lifting"}), n))  # noqa: E731
hear = lambda n: asyncio.run(_all(lambda: vlm.transcribe(b"wav"), n))  # noqa: E731

asyncio.run(vlm.pick(again=True))
assert vlm._live == [D1, D2] and vlm._ears == [W], (vlm._live, vlm._ears)
# Starting cold: both describers unloaded -> one notice, every helper warmed by one call each; asked again -> no notice
from hunt import scan
notices = []
assert asyncio.run(vlm.cold()) == [D1, D2]
assert asyncio.run(scan.wake(notices.append)) and len(hits["d1"]) == len(hits["d2"]) == 1
assert [n["type"] for n in notices] == ["notice"] and notices[0]["message"] == scan.STARTING and notices[0]["at"] > 0
assert asyncio.run(vlm.cold()) == [] and asyncio.run(scan.wake(notices.append)) and len(notices) == 1
hits.clear()
assert asyncio.run(vlm.width()) == 2 and asyncio.run(vlm.width("whisper")) == 2  # slots scale: two describers, two ears
assert all(a == {"l": "yes"} for a in says(8)) and len(hits["d1"]) == len(hits["d2"]) == 4 and "w" not in hits and "s" not in hits
assert all(a[0] == "hi" for a in hear(6)) and len(hits["w"]) == 3 and len(hits["s"]) == 3  # speech: whisper helper and shared, in turns
assert all("/transcriptions" not in u for u in hits["d1"] + hits["d2"])  # never sent to a describer-only helper

hits.clear()
d2.shutdown(), d2.server_close()  # a render takes d2's card back mid-run
assert all(a == {"l": "yes"} for a in says(6)) and vlm._live == [D1] and len(hits["d1"]) == 6 and "s" not in hits
assert asyncio.run(vlm.width()) == 1

hits.clear()
mode["d1"] = 503  # the last helper is busy too: the shared server answers, the scan carries on
assert all(a == {"l": "yes"} for a in says(4)) and vlm._live == [] and vlm.HOST == S and len(hits["s"]) == 4
mode["w"] = 429
hits.clear()
assert all(a[0] == "hi" for a in hear(4)) and "s" in hits and vlm._ears == []  # whisper helper busy: shared hears it
mode.clear()
vlm._picked[0] = 0.0  # next pick: d1 and w are back, d2 still gone
asyncio.run(vlm.pick())
assert vlm._live == [D1] and vlm._ears == [W] and vlm.HOST == D1
for s_ in (d1, w, sh):
    s_.shutdown(), s_.server_close()
print("ok")
