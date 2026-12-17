"""The box on Hunt's first screen reads what she types in her own words (hunt/static/v2/parts/say.js): the name, the
birthday, where they live, usernames, emails, phones, what they say they can't do, people they know, and the rest kept
as typed. Runs the reader in node on a few ways of writing the same things; skipped without node."""
import json
import shutil
import subprocess
from pathlib import Path

SAY = Path(__file__).parent.parent / "hunt" / "static" / "v2" / "parts" / "say.js"
CASES = [
    "Dana Mercer, born 6/14/1987, lives in Brandon, FL. @danamercer dana.mercer@example.com (813) 555-0143 says she cant lift more than 10 lb, husband Luis Mercer",
    "find john q. smith 04-23-02 tampa fl hurt his back 3/5/2026 drives a red f150",
    "instagram.com/their.name",
    "412 Lakeview Dr, Brandon, FL 33511",
    "tell me about maria ruiz",
    "name: Kayla Brooks\nDOB: June 14th, 1990\nSt Petersburg, Florida\nusername kbrooks_90",
]

if node := shutil.which("node"):
    script = f"import({json.dumps(SAY.as_uri())}).then(m => console.log(JSON.stringify({json.dumps(CASES)}.map(m.read))))"
    r = subprocess.run([node, "--experimental-default-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    a, b, c, d, e, f = json.loads(r.stdout)
    assert a["name"] == ["Dana Mercer"] and a["dob"] == "6/14/1987" and a["address"] == ["Brandon, FL"], a
    assert a["handle"] == ["danamercer"] and a["email"] == ["dana.mercer@example.com"] and a["phone"] == ["(813) 555-0143"], a
    assert a["limits"].startswith("Can’t lift more than 10 lb") and a["people"] == ["Luis Mercer, husband"], a
    assert b["name"] == ["John Q. Smith"] and b["dob"] == "04-23-02" and b["injury_date"] == "3/5/2026" and b["address"] == ["Tampa, FL"], b
    assert "hurt his back" in b["extra"] and "drives a red f150" in b["extra"], b
    assert c["name"] == [] and c["link"] == ["instagram.com/their.name"] and not c["extra"], c
    assert d["address"] == ["412 Lakeview Dr, Brandon, FL 33511"] and d["name"] == [], d
    assert e["name"] == ["Maria Ruiz"] and e["address"] == [], e
    assert f["name"] == ["Kayla Brooks"] and f["dob"] == "June 14, 1990" and f["address"] == ["St Petersburg, FL"] and f["handle"] == ["kbrooks_90"], f
    print("ok: say.js reads names, dates, places, handles, emails, phones, limits and people out of plain typing")
else:
    print("skipped: node not found")
