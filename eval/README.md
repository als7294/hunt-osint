# The detective's test set

260 made-up cases for scoring Hunt's AI detective offline, the way the investigator works. Everything
here is synthetic: no real person, account or address. Every account lives on a `*.example` host. No ID numbers,
finances or health data are kept from the generator.

| kind | cases | what the right answer is |
|---|---|---|
| match | 120 | the one true account is "same"; look-alikes are "not same" with the investigator's reason (a city never lived in, a birthday on another day, a middle name that isn't theirs, an age that doesn't fit); a same-name, same-city account with no relative among its friends is "not enough" |
| abstain | 60 | only thin or private accounts: "not enough" for all (private means stop) |
| next | 40 | the next lookup in the investigator's order: Facebook name + city only when the pair is uncommon; an email whose front is a distinctive username; a relative with an uncommon first name, with the city they live in; the likers of that relative's posts when the person isn't among its friends |
| note | 40 | a short note on the chosen account: describe only, "one possible account", every date with its year, the platform named, three sentences at most |

Files: `people/P###.json` (a TLO-like background: names, middle and maiden names, date of birth, ten years of addresses,
relatives with their cities, employers, email, phone), `cases/C###.json` (what the investigator typed, the accounts, `expect`, `why`),
`runs/*.json` (scored runs).

## The hard split

`eval/hard.py` writes 110 messier cases to `cases_hard/H###.json` (same format, plus `trap`, which the runner hides from the
detective) and their people as `people/PH###.json` (copies of `P###` with the one thing each trap needs changed). It was written
from the investigator's notes without reading the detective's judge(), so it tests the investigator's rules against messy profiles instead of mirroring
the code. 11 traps, 10 cases each: nicknames (Bill for William), initials ("J. Smith"), maiden names, people who moved (an old
city from their history in the bio), stale ages ("16 y/o" written years ago vs a fresh one for a 40-year-old), birthday posts a day
late, a relative with the same name in their own city, typos and emoji in names and cities, a city named once in a caption, Spanish
bios ("Cumpleaños 14 de marzo · Vivo en Miami"), and a middle initial that fits next to a full middle name that doesn't. Each
case's `why` gives the investigator's answer and the reason. Run it after `build.py`; scores get a `by_trap` line.

## Running it

```bash
python eval/build.py                                     # rebuild the set (fixed seed: same files every time)
python scripts/eval_detective.py run baseline           # today's detective, offline
python scripts/eval_detective.py run hunt.detective:decide            # a detective that answers decide(board)
python scripts/eval_detective.py compare eval/runs/baseline.json eval/runs/hunt-detective-decide.json   # McNemar
python eval/hard.py                                      # the hard split (after build.py)
python scripts/eval_detective.py run hunt.detective:decide --set hard
python scripts/eval_detective.py selftest
```

The board a detective gets is the case without `expect` and `why`. Its answer:
`{"verdicts": [{"url", "verdict": "same"|"not same"|"not enough", "rule_outs": [{"kind", "text"}]}], "next": {"action", "value", "why"}, "note": "..."}`.
`build.py` needs `profilefoundry` (into the Mac .venv: `uv pip install --python .venv/bin/python profilefoundry==1.0.2`);
the runner needs only Hunt.

## Attribution

The people are generated with **ProfileFoundry** (selvamsriram/ProfileFoundry, PyPI `profilefoundry` 1.0.2; dataset
huggingface.co/datasets/srirxml/ProfileFoundry-Synthetic-Person-Objects), licensed **CC BY 4.0**. Relatives, earlier
addresses, accounts, posts and the expected answers were added by `eval/build.py`.
