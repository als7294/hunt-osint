"""API for the list of every kind of clue Hunt can hold (hunt/cluetypes.py, hunt/cluetypes.json).

- GET /api/clue-types → {types: [{type, group, label, means, source, direction, keeps, seen_as}], groups: [in order],
                         directions: {for|against|both: words}}: the same list the project notes is written from
- GET /api/sources    → {sources: [{name, label, group, holds, kinds?, record_kind?, state?, county?, site?, access?, via?,
                         sites?}], counts, total}: every place Hunt can look (cluetypes.everywhere())
- GET /api/cases/{slug}/coverage → hunt/coverage.py summary(): which sources were asked about what, and what is left
- GET /api/cases/{slug}/profile  → {facts: [{kind, value, in_file, seen, standing, sources: [{url, site, where}]}], kinds}:
                                    the profile so far (hunt/dossier.py): each fact once, with every place it was seen
"""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import cluetypes


async def get_types(req: Request):
    return JSONResponse({"types": cluetypes.load(), "groups": cluetypes.GROUPS, "directions": cluetypes.DIRECTIONS})


async def get_sources(req: Request):
    return JSONResponse(cluetypes.everywhere())  # the registry, the records map's sites and every other reader


async def get_coverage(req: Request):
    from .. import coverage
    from ..app import _case
    return JSONResponse(coverage.summary(_case(req)))


async def get_profile(req: Request):
    from .. import dossier, search
    from ..app import _case
    c = _case(req)
    return JSONResponse({"facts": dossier.facts(c, await search.snapshot(c)), "kinds": dossier.KINDS})


ROUTES = [Route("/api/clue-types", get_types), Route("/api/sources", get_sources), Route("/api/cases/{slug}/coverage", get_coverage),
          Route("/api/cases/{slug}/profile", get_profile)]
