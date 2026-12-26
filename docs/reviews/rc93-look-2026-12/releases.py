"""An upgrade and a step back over the pages of step F: one release draws them on a made-up database and dies, the other
starts on that database and every button is tapped. Each release in a process of its own; no network, no token.

    python releases.py leave <code of the release> <folder>
    python releases.py take  <code of the release> <folder>

"take" prints one line of JSON: the buttons tapped, those that changed something (with what), those that failed, and what
rang at the start."""
import json
import os
import pathlib
import pickle
import sys
import time
from datetime import UTC, datetime, timedelta

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rc93-review-2026-12"))
import chat as stand_in  # noqa: E402

MODE, ROOT, HOME = sys.argv[1], pathlib.Path(sys.argv[2]).resolve(), pathlib.Path(sys.argv[3]).resolve()
stand_in.use(ROOT)
HOME.mkdir(parents=True, exist_ok=True)
BANK = HOME / "bank.json"
if MODE == "leave":
    BANK.write_text(json.dumps({"topics": [{"id": f"{n:02d}_place", "title": f"Place {n}: how it was built", "category": "engineering"}
                                           for n in range(1, 15)]}), encoding="utf-8")


def bench(chat):
    from src import config, control
    for name in ("OUTPUT_DIR", "ASSETS_DIR", "DATA_DIR"):
        folder = HOME / name.lower()
        folder.mkdir(exist_ok=True)
        setattr(config, name, folder)
    facts_file = "reference_facts.json"
    (HOME / "data_dir" / facts_file).write_bytes((ROOT / "data" / facts_file).read_bytes())
    from src.db import PipelineDatabase
    made = PipelineDatabase.__init__
    PipelineDatabase.__init__ = lambda self, path: made(self, path, topic_bank_file=BANK)
    from src.bot_identity import DEVELOPMENT_BOT_ID
    config.TELEGRAM_BOT_TOKEN = f"{DEVELOPMENT_BOT_ID}:made-up"
    b = stand_in.Bench(HOME / "v.db", chat, DEVELOPMENT_BOT_ID, assets=config.ASSETS_DIR)
    b.db.set_setting("layout-migrated", "1")
    b.bot.layout.repost.sleep = lambda s: None
    control.quota_lines = lambda q: []
    return b


def start(b):
    assert b.bot.layout.take()
    assert b.bot.layout.started()
    for _ in range(3):
        b.bot.layout.tick(force=True)
    b.bot.show_dashboard()


def facts(b):
    """What a button may not change by itself."""
    with b.db._conn() as c:
        return {t: [tuple(r) for r in c.execute(q)] for t, q in {
            "topics": "SELECT id, status, priority FROM topics ORDER BY id", "runs": "SELECT run_id, status FROM runs ORDER BY 1",
            "bookings": "SELECT id, status, due_at FROM scheduled_posts ORDER BY id",
            "decisions": "SELECT run_id, decision FROM approvals ORDER BY 1",
            "pause": "SELECT value FROM settings WHERE key = 'scheduler_paused'"}.items()}


def buttons(b, mid):
    return [(x["text"], x["callback_data"]) for row in b.chat.rows(mid) for x in row if x.get("callback_data")]


if MODE == "leave":
    b = bench(stand_in.Chat())
    from src import notifications as notes
    ids = [t["id"] for t in b.db.list_all_topics()]
    for n, status in enumerate(("scheduled", "scheduled", "failed", "publish_unknown")):
        run = f"run_x{n}"
        b.db.create_run(run, ids[n])
        b.db.update_run(run, status, error="It stopped." if status == "failed" else None, script_payload={"title": f"Place {n + 1}"})
        b.db.record_topic_status(ids[n], status, run_id=run)
    at = datetime.now(UTC) + timedelta(days=1)
    b.db.add_scheduled_post("run_x0", "reel", at.isoformat(), [])
    b.db.add_scheduled_post("run_x1", "reel", (at + timedelta(days=1)).isoformat(), [])
    notes.post(b.db, notes.NEEDS, "fail:run_x2", "Production failed", "It stopped.", run="run_x2", emoji="❌", subject="Place 3",
               actions=[{"text": "Details", "callback_data": f"chist:{b.db.run_key('run_x2')}"}])
    notes.post(b.db, notes.NEEDS, "backups", "A backup is late", "9 days.", emoji="🗄")
    gone = notes.post(b.db, notes.NEEDS, "gate:run_x9", "Its checks stopped it", "No.", emoji="⛔")
    notes.close(b.db, gone["id"], notes.DISMISSED)
    notes.post(b.db, notes.INFO, "went-out:1", "Carousel posted", "Out.", emoji="✅")
    start(b)
    home = int(b.db.get_setting("telegram_dashboard_id"))
    left = {}
    for data in ("cdash:", "qrefresh:", "qpage:1", "cstat:", "cposts:", f"cpost:{b.db.run_key('run_x0')}", "cslots:", "cprog:",
                 "v2.topic:05_place", "v2.aside:", "v2.storage:", "v2.figures:"):
        b.tap(data, home)
        left.update({d: t for t, d in buttons(b, home)})
    pinned = b.db.get_telegram_card("layout:notifications")["message_id"]
    left.update({d: t for t, d in buttons(b, pinned)})
    (HOME / "chat.pickle").write_bytes(pickle.dumps(({k: getattr(b.chat, k) for k in ("next", "messages", "files", "answers")},
                                                     left, home, pinned)))
    print(json.dumps({"left": len(left)}))
    sys.stdout.flush()
    os._exit(0)

kept, left, home, pinned = pickle.loads((HOME / "chat.pickle").read_bytes())
old = stand_in.Chat()
vars(old).update(kept)
b = bench(old)
started = []
b.bot.command_handler = b.handler = __import__("src.control", fromlist=["x"]).make_command_handler(
    b.db, lambda: None, lambda *a, extra=None, **k: started.append(extra) or "Started.", assets_dir=HOME / "assets_dir")
before = {i["id"] for i in __import__("src.notifications", fromlist=["x"]).open_items(b.db)}
rang = len([1 for m, _ in old.calls if m == "sendMessage"])
start(b)
from src import notifications as notes  # noqa: E402

rings = [d.get("text", "")[:60] for m, d in b.chat.calls if m == "sendMessage" and d.get("disable_notification") != "true"]
opened = sorted({i["dedupe_key"] for i in notes.open_items(b.db)})
changed, wrong = {}, []
for data, text in left.items():
    was, runs = facts(b), len(started)
    mid = pinned if data.partition(":")[0] in ("n", "np", "nall", "nundo") else int(b.db.get_setting("telegram_dashboard_id"))
    try:
        b.bot.layout.clock = time.time
        b.tap(data, mid)
    except Exception as e:  # noqa: BLE001 - reported
        wrong.append(f"{text} ({data}): {type(e).__name__}: {e}")
    now = facts(b)
    moved = [k for k in was if was[k] != now[k]] + (["a run started"] if len(started) > runs else [])
    if moved:
        changed[f"{text} ({data})"] = moved
    shown = b.chat.messages.get(int(b.db.get_setting("telegram_dashboard_id")), {})
    if not (shown.get("text") or shown.get("rich_message") or shown.get("caption")):
        wrong.append(f"{text} ({data}): an empty page")
print(json.dumps({"tapped": len(left), "changed": changed, "wrong": wrong, "rang at the start": rings, "open": opened},
                 ensure_ascii=False, indent=1))
sys.stdout.flush()
os._exit(1 if wrong else 0)
