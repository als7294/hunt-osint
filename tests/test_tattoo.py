"""Self-check: a tattoo the subject file or her notes describe is looked for by the scan (hunt/scan.py tattoos).
Offline, no model: the parser, the category it makes, and what the scan asks for. Run: uv run python test_tattoo.py"""

import os
import re
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import intake, notes, scan  # noqa: E402
from hunt.case import Case  # noqa: E402

# The ways a file or a note says it
said = {"Tattoo: rose on left forearm": ["rose on left forearm"],
        "She has a tattoo of a rose on her left forearm.": ["rose on left forearm"],
        "Rose tattoo on left forearm; also a scar": ["rose on left forearm"],
        "Tattoos: rose (left forearm); skull, right calf": ["rose on left forearm", "skull on right calf"],
        "Tattoos: unknown": [], "hair brown, eyes blue": []}
for text, want in said.items():
    assert scan.tattoos_in(text) == want, (text, scan.tattoos_in(text))

# Its category: the describer is asked for the design on that body part, either side (a selfie is mirrored)
spec = scan.categories([f"{scan.TATTOO}rose on left forearm"])["tattoo: rose on left forearm"]
assert "a rose on a person's forearm (either side" in spec["question"] and "left" not in spec["question"], spec
assert any(re.search(k, "my new rose tattoo!", re.I) for k in spec["keywords"])  # a caption that says it
assert not any(re.search(k, "a rose garden", re.I) for k in spec["keywords"])  # a rose that isn't a tattoo

# The scan looks for it once the file or a note describes one, beside what she asked for; nothing when none is
case = Case.create("Tattoo test")
assert scan.wanted(case, ["lifting"]) == [scan.ABOUT, "lifting"]
intake.save_subject_file(case, {"physical": {"hair": "brown", "marks": "Tattoo: rose on left forearm"}})
notes.add(case, "Seen at the hearing: skull tattoo on right calf.")
assert scan.wanted(case, ["lifting"]) == [scan.ABOUT, "lifting", "tattoo: rose on left forearm", "tattoo: skull on right calf"], scan.wanted(case, ["lifting"])
print("ok")
