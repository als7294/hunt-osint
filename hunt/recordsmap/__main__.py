"""python -m hunt.recordsmap verify [STATE [COUNTY]] | lookup STATE [COUNTY [TYPE]]"""
import asyncio
import json
import sys

from . import lookup
from .verify import run

if sys.argv[1:2] == ["verify"]:
    print(json.dumps(asyncio.run(run(*sys.argv[2:4]))))
elif sys.argv[1:2] == ["lookup"]:
    print(json.dumps(lookup(*sys.argv[2:5]), indent=1))
else:
    print(__doc__)
