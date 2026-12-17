"""Hunt's local patch to GHunt's People parser: Workspace accounts crash it with KeyError: 'container'.

GHunt (pinned in pyproject [tool.hunt.tools] to mxrch/GHunt main 5ee89392, 2026-04-10, which fixed the cover photo
only, PR #592) still indexes `["metadata"]["container"]` on emails, names, profile info, photos, source ids and app
reachability; Google leaves `container` out of some of those on Workspace accounts, and the whole lookup dies after
finding the account (issues #597, #605; open PR #603 guards them by skipping such entries). Hunt keeps the entries
instead, under "PROFILE" (the one container a profile field can belong to, as #603 already does for cover photos),
so the account's name and picture are still read.
Past that, a Workspace account has no Maps profile, and helpers/gmaps.get_reviews parses Google's non-JSON answer
and dies before GHunt writes its JSON: Hunt treats that answer as "no Maps data".
pc-deps.py runs this after installing GHunt; it is idempotent.

    python scripts/ghunt_patch.py <path to the ghunt package> | selftest
"""

import re
import sys
from pathlib import Path

MARK = "# hunt-patch: container (scripts/ghunt_patch.py)"
FALLBACK = '"PROFILE"'


def patch(src: str) -> str:
    if MARK in src:
        return src
    out = re.sub(r'(\w+)\["metadata"\]\["container"\]', rf'(\1.get("metadata") or {{}}).get("container", {FALLBACK})', src)
    out = out.replace('source_ids_data["container"]', f'source_ids_data.get("container", {FALLBACK})')
    out = out.replace("""photo_data.get("imageUrl").split("=")""", """(photo_data.get("imageUrl") or "=").split("=")""")
    if out == src or '["container"]' in out:
        raise SystemExit("ghunt_patch: people.py doesn't look like the pinned GHunt's; read it before patching")
    return f"{MARK}\n{out}"


MAPS_OLD = """    data = json.loads(req.text[5:])
    if not data[16][8]:"""
MAPS_NEW = """    try:  # a Workspace account has no Maps profile: Google answers with no JSON
        data = json.loads(req.text[5:])
    except ValueError:
        return "empty", stats
    if not data[16][8]:"""


def patch_maps(src: str) -> str:
    if MARK in src:
        return src
    if src.count(MAPS_OLD) != 1:
        raise SystemExit("ghunt_patch: gmaps.py doesn't look like the pinned GHunt's; read it before patching")
    return f"{MARK}\n" + src.replace(MAPS_OLD, MAPS_NEW)


FILES = {"parsers/people.py": patch, "helpers/gmaps.py": patch_maps}


def apply(package: Path) -> list[str]:
    """Patch GHunt's files in place; the ones changed now (none when already patched)."""
    done = []
    for rel, fix in FILES.items():
        path = package / rel
        src = path.read_text(encoding="utf-8")
        if (new := fix(src)) != src:
            path.write_text(new, encoding="utf-8")
            done.append(rel)
    return done


def _selftest():
    upstream = '''
            self.url = '='.join(photo_data.get("imageUrl").split("=")[:-1])
            if app["metadata"]["container"] == container_name:
                self.names[name_data["metadata"]["container"]] = person_name
                self.sourceIds[source_ids_data["container"]] = person_source_ids
'''
    got = patch(upstream)
    assert got.startswith(MARK) and patch(got) == got  # idempotent
    names = {}
    exec(compile("def put(name_data, person_name):\n    names = NAMES\n" +
                 "\n".join(l.strip() for l in got.splitlines() if "self.names" in l).replace("self.names", "    names"),
                 "patched", "exec"), g := {"NAMES": names})
    g["put"]({"metadata": {}}, "Dorian Vell")  # a Workspace name entry without its container: kept under PROFILE
    g["put"]({"metadata": {"container": "CONTACT"}}, "D V")
    assert names == {"PROFILE": "Dorian Vell", "CONTACT": "D V"}, names
    assert '(photo_data.get("imageUrl") or "=")' in got and 'source_ids_data.get("container", "PROFILE")' in got
    maps = "async def get_reviews(as_client, gaia_id):\n    stats = {}\n    req = REQ\n" + MAPS_OLD + \
        '\n        return "empty", stats\n    return "", {"Reviews": 1}\n'
    fixed = patch_maps(maps)
    assert patch_maps(fixed) == fixed
    import asyncio
    import json
    import types
    g = {"json": json, "REQ": types.SimpleNamespace(text="<html>no maps</html>")}
    exec(fixed, g)
    assert asyncio.run(g["get_reviews"](None, "1")) == ("empty", {})  # Google's non-JSON answer: no Maps data
    print("ok: ghunt patch")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        _selftest()
    else:
        print("patched", ", ".join(done) if (done := apply(Path(sys.argv[1]))) else "nothing (already patched)")
