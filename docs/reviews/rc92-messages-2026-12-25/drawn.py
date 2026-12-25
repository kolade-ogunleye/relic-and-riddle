"""The pages as Telegram receives them, drawn by the code of one tree from the same made-up records.

    python drawn.py <root of the code>

The bot is the live one by its number (no real token), Telegram is a stand-in and the network is closed."""
import json
import os
import pathlib
import socket
import sys
import tempfile
import time

ROOT = pathlib.Path(sys.argv[1]).resolve()
sys.path[:0] = [str(ROOT)]
os.chdir(ROOT)
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ROOT / ".env")


def _closed(*a, **k):
    raise OSError("the network is closed in this harness")


socket.socket.connect = socket.create_connection = _closed

from datetime import UTC, datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from src import config, control, notice_conditions, provider_status, telegram_bot  # noqa: E402
from src import notifications as notes  # noqa: E402
from src.bot_identity import PRODUCTION_BOT_ID  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402
from src.operator_jobs import record_not_started  # noqa: E402

config.TELEGRAM_CLEAN_CHAT, config.TIMEZONE = True, "America/Edmonton"
config.TELEGRAM_BOT_TOKEN = token = f"{PRODUCTION_BOT_ID}:made-up"
NOW = datetime(2026, 12, 24, 16, 20, tzinfo=UTC).timestamp()   # 10:20 in Alberta
time.time = lambda: NOW
provider_status.dashboard_lines = lambda: []
control.quota_lines = lambda q: ["ElevenLabs: 61% used"]
control.ready_pools = lambda *a, **k: 1
sent = []


def post(url, timeout=30, **k):
    data = k.get("data") or {}
    sent.append(data.get("text") or data.get("caption") or "")
    return SimpleNamespace(ok=True, status_code=200, headers={"content-type": "application/json"},
                           json=lambda: {"ok": True, "result": {"message_id": 1}})


telegram_bot._post = post
folder = pathlib.Path(tempfile.mkdtemp(prefix="drawn-"))
(folder / "bank.json").write_text(json.dumps({"topics": [
    {"id": f"t{i}", "title": title, "hook": "h", "location": {"name": "X", "country": "Y"}} for i, title in enumerate(
        ("The Gol Gumbaz: A Whispering Vault", "Nazca Lines", "The Red Snake: The Great Wall of Gorgan"), 1)]}),
    encoding="utf-8")
db = PipelineDatabase(folder / "d.db", topic_bank_file=folder / "bank.json")
bot = telegram_bot.TelegramApprovalBot(db=db, bot_token=token, chat_id="7", approver_ids={"7"})
db.set_setting(control.RUNS_DRY_KEY, "false")
db.set_setting("daemon_schedule", json.dumps({"time": "09:00", "timezone": "America/Edmonton"}))
db.create_run("r1", "t2", content_format="reel")
db.update_run("r1", "pending_approval")
db.record_approval("r1", "t2")
with db._conn() as conn:   # yesterday's review
    conn.execute("UPDATE runs SET created_at = ?", (datetime.fromtimestamp(NOW - 86400, UTC).isoformat(),))
    conn.execute("UPDATE approvals SET created_at = ?", (datetime.fromtimestamp(NOW - 3600, UTC).isoformat(),))
control.record_heartbeat(db)
bot.layout.kick = lambda: None
bot.layout.clock = lambda: NOW


def show(title, text, buttons):
    bot._api("sendMessage", data={"chat_id": "7", "text": text, "parse_mode": "HTML"})
    print(f"--- {title}\n{notes.plain(sent[-1])}\n" + "\n".join("[ " + " | ".join(b["text"] for b in row) + " ]"
                                                               for row in buttons) + "\n")


def pinned(title):
    tag = {"tag": bot.layout._tag()} if hasattr(bot.layout, "_tag") else {}
    show(title, *notes.render(db, NOW, db.run_key, **tag))


db.set_setting("layout_migrated", "1")
bot.layout.repost.back(NOW - 90 * 60)          # off from 08:50 to 10:20, over the daily run at 09:00
if not hasattr(notes, "apply_table"):
    record_not_started(db, "Daily run", "the bot was off")
notice_conditions.sync(db, NOW)
pinned("The pinned card after the bot was off over the daily run, with a review waiting")
bot.layout.push(NOW)
print(f"--- What the lock screen shows\n{sent[-1]}\n")
home, rows = control.dashboard_text_and_buttons(db, "Fri 25 Dec 09:00 ABT", assets_dir=folder)
show("Home", home, rows)
status, rows = control.make_command_handler(db, lambda: "Fri 25 Dec 09:00 ABT", lambda *a, **k: "",
                                            assets_dir=folder)("cstat", "")
show("Status", "\n".join(status.splitlines()[:14]) + "\n…", rows)
notes.post(db, "info", "paused-skip", "Scheduled run skipped", "Everything is paused.", emoji="⏸")
notes.post(db, "info", "voice-fallback", "Fallback voice unavailable", "Runs go on.", emoji="🎙")
show("What happened (Notices before)", *control.make_command_handler(db, lambda: None, lambda *a, **k: "")("cnotices", ""))
for item in notes.open_items(db):
    notes.close(db, item["id"])
notes.post(db, "info", "posted:r1", "Posted", "", emoji="✅", subject="Gol Gumbaz")
notes.set_checks(db, True)
pinned("The pinned card when nothing needs you")
