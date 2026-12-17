"""A monthly look, end to end on the fictional demo case, offline: after her report, the look reads one new post
(posted months ago, found now) and the scan flags it. She is told in the app (alerts, the home screen's "1 case
changed"), the update export holds that post and only it, and a full report taken now marks it "New since the report
of <date>". Run: python test_monitoring.py
"""

import os
import tempfile
import time

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_OFFLINE"] = "1"
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

from hunt import demo, posts, report, scan, search, watch  # noqa: E402
from hunt.seed import now  # noqa: E402

c = demo.build()
c.reopen()  # the demo is built closed; a watched case is open
watch.start(c, 30)
c.audit("report exported", {"format": "pdf", "screening": False, "tampered": 0})  # her first report
first = report.last_report(c)
time.sleep(1.1)
started = now()
pid = c.db.execute("insert into posts (source, account_url, url, posted_at, text, origin, fetched_at) values "
                   "('Bluesky', ?, ?, '2026-06-20T15:00:00+00:00', 'Helped a friend move a piano (DEMO).', 'fetched', ?)",
                   (demo.BSKY, f"{demo.BSKY}/post/demo-piano", now())).lastrowid
file, sha = posts.store(c, demo.MEDIA / "moving-day.jpg")
mid = c.db.execute("insert into media values (null, ?, 'image', ?, ?, null, null)", (pid, file, sha)).lastrowid
before = {h["id"] for h in scan.hits(c)}
scan._hit(c, lambda e: None, {"id": pid, "posted_at": "2026-06-20T15:00:00+00:00"}, {"id": mid, "file": file}, "lifting",
          "Two people carrying a piano down steps", None, None, 0.8, "2026-03-02", file)
scan.set_status(c, c.db.execute("select max(id) from hits").fetchone()[0], "kept")
watch._alert(c, [h for h in scan.hits(c) if h["id"] not in before], [], watch.new_posts(c, started))

# she is told in the app
assert [a["text"] for a in watch.alerts(c)] == ["1 new flagged post", "1 new post on Bluesky since the date of loss"], watch.alerts(c)
assert watch.due_list()["line"] == "1 case changed", watch.due_list()

labels = {k: v["label"] for k, v in scan.CATEGORIES.items()}
args = (c, search.build(c), posts.list_posts(c), scan.hits(c), c.verify())
# the update: that post only, though it was posted before the last report
up = report.compose(*args, labels=labels, prefs=demo.PREFS, update_since=first[:10])
assert up["header"]["title"].startswith("Update: 1 new post since"), up["header"]["title"]
assert [x["caption"] for x in up["exhibits"] if x["id"].startswith(("E-", "p"))] == ["Helped a friend move a piano (DEMO)."], up["exhibits"]
# a full report now marks it
full = report.compose(*args, labels=labels, prefs=demo.PREFS)
new = [x for x in full["exhibits"] if x.get("new_since")]
assert len(new) == 1 and new[0]["new_since"] == first[:10], [(x["no"], x.get("new_since")) for x in full["exhibits"]]
page = report.to_html(c, full)
assert f"New since the report of {report._long(first[:10])}" in page and "1 new post was found (Exhibit" in page
print("ok: a monthly look's new post reaches her alerts, the update and the next report")
