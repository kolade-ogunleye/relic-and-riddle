"""An upgrade and a step back over the review, on one database and one chat; each release in a process of its own.

    python versions.py leave <code of the release> <folder>   four episodes: one whose review is open, one approved with its
                       [typing]                               Undo running, one approved and booked, one more waiting; then the
                                                              process dies. typing: while the text typed for the open one is
                                                              still checked
    python versions.py take  <code of the release> <folder>   this one starts on that, every button left in the chat is tapped,
                                                              then the Undo, then an approval from its own card

"take" prints one line of JSON and ends with 1 when something was lost or decided by itself. No network, no token, no
provider; the runs are the development run under tests/fixtures/ui02_review_v2 with stand-in media."""
import json
import os
import pathlib
import pickle
import shutil
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chat as stand_in  # noqa: E402

MODE, ROOT, HOME = sys.argv[1], pathlib.Path(sys.argv[2]).resolve(), pathlib.Path(sys.argv[3]).resolve()
stand_in.use(ROOT)
RUN = "run_gol_gumbaz_whispering_gallery_1793278143"
TYPED = "A caption I typed myself."


def bench(kept=None):
    from src import config, release, telegram_bot
    HOME.mkdir(parents=True, exist_ok=True)
    bank = HOME / "bank.json"
    if not bank.exists():
        bank.write_text(json.dumps({"topics": [{"id": f"t{i}", "title": f"Topic {i}", "hook": "h", "location": {
            "name": f"Place {i}", "country": "Y"}} for i in range(1, 6)]}), encoding="utf-8")
    config.OUTPUT_DIR, config.VOICE_LICENCE_GATE = HOME / "output", False
    from src.db import PipelineDatabase
    made = PipelineDatabase.__init__
    PipelineDatabase.__init__ = lambda self, path: made(self, path, topic_bank_file=bank)
    release.write_release_report = lambda run, dry_run=False: json.loads(
        (pathlib.Path(run["master_video_path"]).parent / "release_report.json").read_text(encoding="utf-8"))
    telegram_bot._video_dimensions = lambda path: {}
    b = stand_in.Bench(HOME / "v.db", kept or stand_in.Chat(), 1)
    b.skew, clock = 0.0, time.time
    time.time = b.bot.review.clock = b.bot.layout.clock = lambda: clock() + b.skew   # the seconds between two taps
    b.bot.layout.repost.sleep = lambda s: None
    return b


def start(b):
    """What the long-running bot's renderer does when it starts, and its first rounds."""
    assert b.bot.layout.take()
    assert b.bot.layout.started()
    for _ in range(3):
        b.bot.layout.tick(force=True)


def an_episode(b, name, topic):
    root = HOME / "output" / name
    shutil.copytree(ROOT / "tests/fixtures/ui02_review_v2" / RUN, root)
    report = json.loads((root / "release_report.json").read_text(encoding="utf-8"))
    report.update(status="pass", checks=[{**c, "status": "pass"} for c in report["checks"]])
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    (root / "master.mp4").write_bytes(b"a video of " + name.encode())
    from PIL import Image
    Image.new("RGB", (20, 20), "blue").save(root / "thumbnail_cover.jpg")
    payload = {**json.loads((root / "script_metadata.json").read_text(encoding="utf-8")), "topic_id": topic}
    b.db.create_run(name, topic)
    b.db.update_run(name, "pending_approval", script_payload=payload, master_video_path=root / "master.mp4",
                    thumbnail_cover_path=root / "thumbnail_cover.jpg")
    assert b.bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, name)


def shown(b):
    review = b.bot.review
    return review.board() if hasattr(review, "board") else review.message()


def on_screen(b, name):
    """This episode's review, up and its buttons there to press."""
    b.skew += 10
    if hasattr(b.bot.review, "open"):
        assert b.bot.review.open(name)
    elif (b.bot.review.view() or {}).get("run") != name:
        b.tap(f"rvshow:{b.db.run_key(name)}", shown(b))
    b.skew += 10
    assert b.bot.review.view()["run"] == name, b.bot.review.view()
    return shown(b)


def press(b, words):
    mid = shown(b)
    data = next((x["callback_data"] for row in b.chat.rows(mid) for x in row if words in x["text"]
                 and x["callback_data"] != "v2.label:"), None)
    assert data, (words, [[x["text"] for x in row] for row in b.chat.rows(mid)], b.chat.messages[mid].get("caption"))
    return b.tap(data, mid)


def approve(b, name):
    on_screen(b, name)
    if any(words in x["text"] for row in b.chat.rows(shown(b)) for x in row for words in ("Open it again", "Resend for", "Open Posts")):
        # its posts are written by another release: its own fix, which makes the record again (main.request_approval)
        again.append(name)
        run = b.db.get_run(name)
        # as main._recredited writes the credits again: the fixture has no ledger to write them from, so the one line that
        # rc92 no longer posts is taken out here
        payload = {k: "\n".join(x for x in v.split("\n") if "This video is licensed CC BY-SA" not in x) if isinstance(v, str)
                   else v for k, v in run["script_payload"].items()}
        b.db.update_run(name, "pending_approval", script_payload=payload)
        run = b.db.get_run(name)
        assert b.bot.send_approval_request(run["master_video_path"], run["thumbnail_cover_path"], run["script_payload"], name)
        on_screen(b, name)
    if any("Show Approve" in x["text"] for row in b.chat.rows(shown(b)) for x in row):
        press(b, "Show Approve")
        b.skew += 10
    said = press(b, "Approve")
    assert b.db.get_approval(name)["decision"] == "approved", said


again = []


def decisions(b):
    return {n: (b.db.get_approval(n) or {}).get("decision") for n in ("one", "two", "three", "four")}


def end(b):
    """The process dies here: nothing is closed."""
    (HOME / "chat.pickle").write_bytes(pickle.dumps({k: getattr(b.chat, k) for k in ("next", "messages", "files", "answers")}))
    os._exit(0)


if MODE == "leave":
    b = bench()
    start(b)
    for n, name in enumerate(("one", "two", "three", "four"), 1):
        an_episode(b, name, f"t{n}")
    approve(b, "three")
    b.db.add_scheduled_post("three", "reel", (datetime.now(UTC) + timedelta(hours=9)).isoformat(), [])
    b.db.update_run("three", "scheduled")
    approve(b, "two")
    on_screen(b, "one")
    if "typing" not in sys.argv:
        print(json.dumps({"left": decisions(b), "messages": len(b.chat.messages)}))
        sys.stdout.flush()
        end(b)
    never = threading.Event()
    real = b.handler
    b.handler = b.bot.command_handler = lambda c, a: never.wait() if c == "edittext" else real(c, a)
    press(b, "Edit text")
    asked = threading.Thread(target=b.type, args=(TYPED,), daemon=True)
    asked.start()
    deadline = time.time() + 20
    while not b.bot.jobs.active and time.time() < deadline:
        time.sleep(.05)
    time.sleep(1)
    print(json.dumps({"left": decisions(b), "messages": len(b.chat.messages)}))
    sys.stdout.flush()
    end(b)

old = stand_in.Chat()
vars(old).update(pickle.loads((HOME / "chat.pickle").read_bytes()))
left = [(mid, x["text"], x["callback_data"]) for mid in sorted(old.messages) for row in old.rows(mid) for x in row
        if x.get("callback_data")]
b = bench(old)
b.skew = 30.0
wrong, before = [], decisions(b)
start(b)


def check(ok, what):
    if not ok:
        wrong.append(what)


check(decisions(b) == before == {"one": "pending", "two": "approved", "three": "approved", "four": "pending"},
      f"decided by the start: {before} -> {decisions(b)}")
words = json.dumps(list(b.chat.messages.values()), ensure_ascii=False)
from src import notifications as notes  # noqa: E402

check("typing" not in sys.argv or TYPED in words or any(TYPED in str(i) for i in notes.recent(b.db, 50) + notes.open_items(b.db)), "the typed text is gone")
for mid, text, data in left:
    if "Undo" in text:
        continue
    try:
        b.skew += 10
        b.tap(data, mid)
    except Exception as e:  # noqa: BLE001 - reported
        wrong.append(f"{text}: {type(e).__name__}: {e}")
check(decisions(b) == before, f"an old button decided: {decisions(b)}")
check(len(b.chat.answers) >= len(left) - 2, f"{len(left)} buttons, {len(b.chat.answers)} answers")
undo = next((i for i in notes.open_items(b.db) + notes.recent(b.db, 50) if i["dedupe_key"] == "posted:two"), None)
check(undo and any("rvua" in a["callback_data"] for a in undo["actions"]), "the running Undo has no button")
b.bot.review.tap({"id": "undo", "data": f"rvua:{b.db.run_key('two')}", "from": {"id": 7, "first_name": "Op"},
                  "message": {"message_id": 1, "chat": {"id": 7}}}, b.handler)
check(decisions(b)["two"] == "pending", f"Undo did not work: {b.chat.answers[-1]}")
check([p["run_id"] for p in b.db.list_scheduled_posts(("pending",))] == ["three"], "the booking is not as it was")
for name in ("one", "two", "four"):
    try:
        approve(b, name)
    except Exception as e:  # noqa: BLE001 - reported
        wrong.append(f"{name} cannot be approved: {type(e).__name__}: {e}")
print(json.dumps({"buttons tapped": len(left), "messages": len(b.chat.messages), "opened again first": again,
                  "wrong": wrong}, ensure_ascii=False))
sys.stdout.flush()
os._exit(1 if wrong else 0)
