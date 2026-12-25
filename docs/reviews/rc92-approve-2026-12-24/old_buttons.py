"""Taps every button given on one tree of the code, with a stand-in for Telegram, and writes what each did.

    python old_buttons.py <root of the code> <result.json> <button codes, a file or a comma list>

Run once on this release and once on the earlier tag (git archive v1.0.0-rc89), each in its own process. Every tap has a
database of its own: one review waiting on the review card, one approved and booked, one topic queue. The command
handler is the real one; what would start a run, a batch, a post or a deployment is a recorder. The network is closed.
Recorded for each tap: the answer (toast), the commands started, and every row of the tables that hold decisions, runs,
bookings, topics and settings (the bot's own drawing records left out) that the tap changed."""
import json
import os
import pathlib
import socket
import sys
import tempfile

ROOT, OUT, CODES = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve(), sys.argv[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.chdir(ROOT)
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ROOT / ".env")   # no settings file is read, as in the tests


def _closed(*a, **k):
    raise OSError("the network is closed in this harness")


socket.socket.connect = socket.create_connection = _closed

import pytest  # noqa: E402
import test_ui01e_review_panel as rig  # noqa: E402

from src import config, control  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402

DRAWING = ("telegram", "layout", "notif", "review-panel", "review-approve-number", "progress", "active_progress",
           "note", "last_")


def state(db) -> dict:
    out = {}
    with db._conn() as conn:
        for table, key in (("approvals", "run_id"), ("runs", "run_id"), ("scheduled_posts", "id"), ("topics", "id"),
                           ("settings", "key")):
            for row in conn.execute(f"SELECT * FROM {table}"):
                row = dict(row)
                if table == "settings" and str(row["key"]).startswith(DRAWING):
                    continue
                row = {k: v for k, v in row.items() if k not in ("updated_at", "telegram_message_id")}
                out[f"{table}:{row[key]}"] = json.dumps(row, default=str)
    return out


def argument(code: str, db) -> str:
    """A target such as the button is drawn with: the waiting review, the approved one, a topic or a booking."""
    waiting, booked = db.run_key("waits"), db.run_key("booked")
    topic = db.list_all_topics()[2]["id"]
    revision = f"{(db.get_approval('waits') or {}).get('revision') or 0:x}"
    if code in ("v2.ok",):
        return f"{waiting}:0:{revision}"
    if code == "v2.undo":
        return f"{booked}:{(db.get_approval('booked') or {}).get('revision') or 0:x}"
    if code in ("approve", "reject", "regen", "rva", "rvr", "rvg", "rve"):
        return f"{waiting}:{revision}"
    if code.startswith("rv"):
        return f"{waiting}:sum" if code == "rvt" else waiting
    if code in ("rvua", "undoappr", "cpost", "postnow", "postnowask", "newversionask"):
        return booked
    if code in ("cancelask", "cancelpost", "movepost", "retrypost", "carexpire"):
        return str(db.list_scheduled_posts(("pending",))[0]["id"])
    if code in ("qbump", "qdrop", "qrender", "requeue", "imagehelp", "upload"):
        from src.telegram_images import topic_ref
        return topic_ref(topic)
    if code in ("chist", "resend", "rerender", "runstop", "runstopok", "unqueue", "simpub", "promote", "postreal"):
        return waiting
    return ""


def tap(code: str, where: str) -> dict:
    patch, started = pytest.MonkeyPatch(), []
    folder = pathlib.Path(tempfile.mkdtemp(prefix="old-buttons-"))
    for name, value in (("TELEGRAM_CLEAN_CHAT", True), ("REVIEW_UNDO_MINUTES", 10.0),
                        ("REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0)):
        patch.setattr(config, name, value)
    patch.setattr(rig.telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})
    bank = folder / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": f"0{i}_topic", "title": f"Topic {i}", "hook": "h",
                                            "location": {"name": "X", "country": "Y"}} for i in range(1, 5)]}),
                    encoding="utf-8")
    db = PipelineDatabase(db_path=folder / "test.db", topic_bank_file=bank)
    bot, fake = rig.make_bot(db, patch)
    for run in ("booked", "waits"):
        root, payload = rig.a_review(db, folder, patch, run)
        mid = rig.deliver(bot, db, root, payload, run)
        if run == "booked":
            from datetime import UTC, datetime, timedelta
            db.update_approval_decision(run, "approved", "telegram:7")
            db.update_run(run, "scheduled")
            db.add_scheduled_post(run, "reel", (datetime.now(UTC) + timedelta(hours=8)).isoformat(), [])
            bot.review.draw()
    mid = bot.review.message()

    def record(name):
        return lambda *a, **k: started.append([name, *map(str, a)]) or f"({name})"
    handler = control.make_command_handler(
        db, lambda: None, record("start a run"), assets_dir=folder / "assets", apply_updates=record("update"),
        propose_topics=record("research"), produce_batch=record("start a batch"), send_photo=record("photo"),
        run_actions={name: record(name) for name in (
            "postnow", "promote", "cancelpost", "movepost", "retrypost", "retryreel", "rebook", "resend", "rerender",
            "newversion", "simpub", "pubok", "pubno", "ytshort", "deploy")})
    data = code if ":" in code else f"{code}:{argument(code, db)}"
    query = {"id": "q", "data": data, "from": {"id": 7, "first_name": "Op"},
             "message": {"message_id": mid if where == "the review card" else 9000, "chat": {"id": 100}}}
    before = state(db)
    fake.calls.clear()
    bot.layout.start = lambda: None
    real = bot._api
    patch.setattr(bot, "_api", lambda m, timeout=30, **kw: [{"update_id": 5, "callback_query": query}]
                  if m == "getUpdates" else real(m, timeout, **kw))
    error = ""
    try:
        bot.poll_once(handler, timeout=0)
        bot.drain()
    except Exception as e:  # noqa: BLE001 - recorded
        error = f"{type(e).__name__}: {e}"
    after = state(db)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    told = [d.get("text") or "" for m, d in fake.calls if m == "answerCallbackQuery"]
    wrote = [str(d.get("text") or "")[:90] for m, d in fake.calls if m in ("sendMessage", "editMessageText")]
    patch.undo()
    return {"data": code, "where": where, "answer": told, "started": started, "changed": changed, "error": error,
            "wrote": wrote[-1:]}


codes = pathlib.Path(CODES).read_text(encoding="utf-8").split() if pathlib.Path(CODES).is_file() else CODES.split(",")
results = [tap(code, where) for code in codes for where in (("the review card", "another message")
                                                            if code.startswith(("v2.", "rva", "approve")) else
                                                            ("the review card" if code.startswith("rv") else
                                                             "another message",))]
OUT.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
print(len(results), "taps written")
