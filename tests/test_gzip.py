# The frontend and JSON go gzipped; event streams, evidence and media never do (app._Zip).
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from hunt.app import _Zip

big = "x" * 5000
app = Starlette(routes=[
    Route("/v2/app.js", lambda r: PlainTextResponse(big, media_type="text/javascript")),
    Route("/api/jobs/1/events", lambda r: StreamingResponse(iter([big]), media_type="text/event-stream")),
    Route("/evidence/case/a.jpg", lambda r: PlainTextResponse(big, media_type="image/jpeg")),
    Route("/api/cases/a/report.pdf", lambda r: PlainTextResponse(big, media_type="application/pdf")),
], middleware=[Middleware(_Zip)])
c = TestClient(app)
h = {"Accept-Encoding": "gzip"}
assert c.get("/v2/app.js", headers=h).headers.get("content-encoding") == "gzip"
for p in ("/api/jobs/1/events", "/evidence/case/a.jpg", "/api/cases/a/report.pdf"):
    assert "content-encoding" not in c.get(p, headers=h).headers, p
assert c.get("/v2/app.js", headers=h).text == big  # same bytes after the client unzips
print("ok")
