"""QF-69b measurements: a Stories or carousel booking cancelled from Posting, on every photo path.

    python measure.py <repo root>

Runs on the base (d4f77e00, a git checkout or a `git archive` export) and on the commit, with the real coordinator and a real database and a stub publisher
(nothing is sent). Reads committed inputs only (the measured root's src/, main.py and tracked data/), prints JSON,
writes nothing in the repository (a throwaway database and app root in the system temp folder; no .env is read: that
app root has none). Cases, each for Stories and for a carousel:
  before_start  cancelled as the poster begins its checks: the cancel is accepted and nothing is uploaded;
  during_pass   cancelled after the pass read the booking, before the poster runs: nothing is uploaded;
  after_begin   cancelled while the upload is in flight: the cancel is refused (never "cancelled") and the booking
                ends published;
  retry_tap     (Stories) a second Retry tap while the first retry uploads: one upload only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(sys.argv[1]).resolve()
TMP = Path(tempfile.mkdtemp(prefix="qf69b-measure-"))
os.environ["RELIC_APP_ROOT"] = str(TMP)   # its .env is the app root's, and this one has none
listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "data", "fonts"], capture_output=True, text=True)
if listed.returncode == 0:
    for tracked in listed.stdout.splitlines():   # the committed data files and fonts only
        (TMP / tracked).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / tracked, TMP / tracked)
else:   # a `git archive` export of a commit: everything in it is committed
    for folder in ("data", "fonts"):
        if (ROOT / folder).is_dir():
            shutil.copytree(ROOT / folder, TMP / folder)
sys.path.insert(0, str(ROOT))

import main
from src import release
from src.db import PipelineDatabase

release.story_credit_problems = lambda d: []
POSTED = {"status": "published", "post_urls": {"instagram": "u"}}
n = 0


def booked(kind):
    global n
    n += 1
    folder = TMP / f"case{n}"
    db = PipelineDatabase(folder / "p.db", topic_bank_file=TMP / "data" / "topics" / "topic_bank.json")
    run_id = f"qf69b-{n}"
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    frames = folder / run_id / ("stories" if kind == "story" else "carousel")
    frames.mkdir(parents=True)
    frame = frames / "01.jpg"
    frame.write_bytes(b"x")
    db.update_run(run_id, "published", master_video_path=folder / run_id / "m.mp4",
                  script_payload={"title": "T", "caption": "c"})
    post = db.add_scheduled_post(run_id, kind, (datetime.now(UTC) - timedelta(minutes=1)).isoformat(), [str(frame)],
                                 status="pending" if kind == "story" else "waiting")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, False
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    c._alert = lambda text, **k: None
    c._binding_problem = lambda run_id: ""
    c._carousel_request = lambda *a, **k: ("caption", "")
    return c, db, run_id, post


def status(db, post):
    with db._conn() as conn:
        return conn.execute("SELECT status FROM scheduled_posts WHERE id = ?", (post,)).fetchone()[0]


def read(db, post):
    return next(p for p in db.list_scheduled_posts(("pending", "waiting", "failed")) if p["id"] == post)


def case(kind, when):
    c, db, run_id, post = booked(kind)
    uploads, said = [], {}

    def publish(*a, **k):
        uploads.append(1)
        if when == "after_begin":
            said["reply"] = c.cancel_post(post)
        return POSTED

    c.publisher = SimpleNamespace(publish_photos=publish)
    if when == "before_start":
        c._binding_problem = lambda run_id: said.setdefault("reply", c.cancel_post(post)) and ""
    the_read = read(db, post)
    if when == "during_pass":
        said["reply"] = c.cancel_post(post)
    c._post_photos(the_read, db.get_run(run_id), kind)
    final = status(db, post)
    told_cancelled = "booking cancelled" in said["reply"]
    if when == "after_begin":
        safe = not told_cancelled and final == "published"
    else:
        safe = told_cancelled and not uploads and final == "cancelled"
    return {"kind": kind, "case": when, "reply": said["reply"], "uploads": len(uploads), "final": final, "safe": safe}


def retry_tap():
    c, db, _run_id, post = booked("story")
    db.update_scheduled_post(post, "failed", detail={"failed": {"instagram": "x"}, "part": 1})
    uploads, said = [], {}

    def publish(*a, **k):
        uploads.append(1)
        if len(uploads) == 1:
            said["second"] = c.retry_post(post)
        return POSTED

    c.publisher = SimpleNamespace(publish_photos=publish)
    c.retry_post(post)
    return {"kind": "story", "case": "retry_tap", "reply": said.get("second"), "uploads": len(uploads),
            "final": status(db, post), "safe": len(uploads) == 1}


rows = [case(k, w) for w in ("before_start", "during_pass", "after_begin") for k in ("story", "carousel")]
rows.append(retry_tap())
print(json.dumps({"root": str(ROOT), "safe": sum(r["safe"] for r in rows), "of": len(rows),
                  "posted_after_a_cancel": sum(1 for r in rows if r["case"] in ("before_start", "during_pass")
                                               and r["uploads"]),
                  "told_cancelled_yet_posted": sum(1 for r in rows if "booking cancelled" in (r["reply"] or "")
                                                   and r["final"] == "published"),
                  "rows": rows}, indent=2, ensure_ascii=False))
shutil.rmtree(TMP, ignore_errors=True)
