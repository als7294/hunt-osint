"""The demo's social media export, read as the investigator's client would (AGENTS.md "What Hunt may say"): every account is
possible, one zone and one date style, and Appendix B never reads as a program's log. Offline: uv run python test_report_plain.py"""
import os
import re
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)
os.environ["HUNT_OFFLINE"] = "1"
os.environ["HUNT_PROXY"] = "http://127.0.0.1:9"  # a proxy in use is never mentioned

from hunt import demo, report  # noqa: E402

case = demo.build()
page = (case.dir / "exports" / f"{case.name}-report.html").read_text(encoding="utf-8")
text = __import__("html").unescape(re.sub(r"<(style|script)[\s\S]*?</\1>|<[^>]+>", " ", page))

# possible, never chosen (a video's "chosen frame" is her own pick of a picture, not a call on whose account it is)
assert not re.search(r"\bchosen (?!frame)", text, re.I), re.findall(r".{40}\bchosen (?!frame).{30}", text)
assert "the possible tiktok account" in text.lower() and "→" not in text and "selected as a possible account" not in text

# no tool as the actor, no proxy, no notes to self, no site tally
for word in ("maigret", "whatsmyname", "user_scanner", "proxy", "booking source", "sites checked", "found of"):
    assert word not in text.lower(), word
assert re.search(r"\d+ sites were checked for the username 'dorianvell' on \w+ \d{1,2}, \d{4}: \d+ possible accounts?", text), "the searches, in her words"
assert "file fingerprint (SHA-256)" in text and "SHA-256 hash" not in text

# one style: no ISO date in a sentence (file names and addresses keep theirs), no weekday-and-ISO stamp
assert not re.search(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{4}-\d\d-\d\d", text)
prose = re.sub(r"\S*(?:Exhibits/|https?://)\S*", " ", text)
assert not re.search(r"\b\d{4}-\d\d-\d\d\b", prose), re.findall(r".{30}\b\d{4}-\d\d-\d\d\b.{10}", prose)[:3]

# one zone: an evening capture is the same day in a sentence, on the cover and in its file name
late = "2026-12-06T01:37:00+00:00"  # 6:37 PM on December 5 in Phoenix
report._ZONE["tz"] = "America/Phoenix"
assert report._when(late, "America/Phoenix", False) == "December 5, 2026" == report._long(late)
assert report._when(late, "America/Phoenix") == "December 5, 2026 at 6:37 PM MST"
assert report.local_day(late) == "2026-12-05" and report._when("2026-12-06", "America/Phoenix") == "December 6, 2026"

# the log, folded: a line a day, searches and decisions counted
log = [{"when": "x", "day": "December 5, 2026", "kind": k, "what": w} for k, w in
       (("", "case opened"), ("search", "a"), ("search", "b"), ("kept as possible", "c"), ("set aside", "d"), ("", "case opened"))]
assert report._log_brief(log) == [("December 5, 2026", "case opened; 2 searches run; 1 possible account or record reviewed and kept as possible; "
                                   "1 possible account or record reviewed and set aside.")], report._log_brief(log)
assert report.alleged({"t": ["The chosen Facebook account is private", "rare (taken on 3 of 1191 sites checked)"], "url": "the chosen x account"}) == \
    {"t": [report.alleged("The chosen Facebook account is private"), "rare"], "url": "the chosen x account"}
assert report.alleged("The chosen Facebook account says").startswith("The possible Facebook account")
print("ok")
