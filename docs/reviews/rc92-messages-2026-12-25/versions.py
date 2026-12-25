"""An upgrade and a step back, on one database (rc89, rc91 and this release; each in a process of its own).

    python versions.py write <root of the code> <folder>    that release leaves messages, a review and bookings behind
    python versions.py open  <root of the code> <folder>    this one starts on them, draws its pages and taps every button

"open" prints one line of JSON: what rang by the start alone, the messages still open with their place, how many buttons
were tapped, and what any of them started (nothing may). The network is closed."""
import json
import os
import pathlib
import re
import socket
import sys

MODE, ROOT, HOME = sys.argv[1], pathlib.Path(sys.argv[2]).resolve(), pathlib.Path(sys.argv[3]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.chdir(ROOT)
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ROOT / ".env")


def _closed(*a, **k):
    raise OSError("the network is closed in this harness")


socket.socket.connect = socket.create_connection = _closed

from src import config, control, notice_conditions  # noqa: E402
from src import notifications as notes  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402
from src.telegram_bot import TelegramApprovalBot  # noqa: E402

config.TELEGRAM_CLEAN_CHAT = True
# (key, title, whether its sender asks for you, a button)
LEFT = [("backups", "Backups need attention", 1, "cstat:"), ("shipped-changed", "A release changed files", 1, "cstat:"),
        ("photos-not-ready", "Photo sets not ready", 1, "cimages:"), ("queue-empty", "No topic is ready", 1, "qrefresh:"),
        ("fail:gone", "Run failed", 1, "chistory:"), ("posted:gone", "Posted", 0, ""), ("job:1", "Fetching done", 0, "jobs:"),
        ("daily-skipped", "Today's run was skipped", 1, ""), ("cancel:gone", "Render cancelled", 0, "chistory:"),
        ("rejected:gone", "Rejected", 0, ""), ("post-failed:9", "Carousel held", 1, "cposts:"),
        ("service-state", "Back online", 0, ""), ("voice-fallback", "Fallback voice unavailable", 0, ""),
        ("maintenance:weekly", "Weekly update check", 0, ""), ("paused-skip", "Scheduled run skipped", 0, "")]


def bot_on(folder):
    bank = folder / "bank.json"
    if not bank.exists():
        folder.mkdir(parents=True, exist_ok=True)
        bank.write_text(json.dumps({"topics": [{"id": f"t{i}", "title": f"Topic {i}", "hook": "h", "location": {
            "name": "X", "country": "Y"}} for i in range(1, 6)]}), encoding="utf-8")
    db = PipelineDatabase(folder / "v.db", topic_bank_file=bank)
    bot = TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())
    bot.layout.kick = lambda: None
    return db, bot


db, bot = bot_on(HOME)
if MODE == "write":
    db.create_run("r1", "t1", content_format="reel")
    db.update_run("r1", "pending_approval")
    db.record_approval("r1", "t1")
    for key, title, needs, button in LEFT:
        notes.post(db, notes.NEEDS if needs else notes.INFO, key, title, "Its words.",
                   actions=[{"text": "Open", "callback_data": button}] if button else [])
    notice_conditions.sync(db)
    notes.clear_pushes(db, [i["id"] for i in notes.open_items(db)])   # they rang there
    print(json.dumps({"left": len(notes.open_items(db))}))
    sys.exit(0)

started = []


def recorder(name):
    return lambda *a, **k: started.append(name) or f"({name})"


if hasattr(notes, "apply_table"):   # the start of this release's renderer
    notes.apply_table(db)
notice_conditions.sync(db)
rang = [i["dedupe_key"] for i in notes.pending_pushes(db)]
handler = control.make_command_handler(
    db, lambda: None, recorder("a run"), assets_dir=HOME / "assets", apply_updates=recorder("an update"),
    propose_topics=recorder("research"), produce_batch=recorder("a batch"),
    run_actions={n: recorder(n) for n in ("postnow", "promote", "cancelpost", "movepost", "rerender", "resend", "pubok",
                                          "pubno", "ytshort", "newversion", "retrypost")})
seen, waiting, errors = set(), ["cnotices:", "cstat:", "cdash:"], []
while waiting:   # every button of the pinned card, Home, Status and What happened, and what those pages offer
    data = waiting.pop(0)
    if data in seen or len(seen) > 400:
        continue
    seen.add(data)
    code, _, target = data.partition(":")
    try:
        if code == "np":
            notes.open_list(db, target)
            rows = notes.render(db)[1]
        elif code == "n":
            notes.set_view(db, 1, int(target.split(":")[0]))
            rows = notes.render(db)[1]
        elif code in ("cnotices", "cstat"):
            rows = handler(code, target)[1]
        elif code == "cdash":
            rows = control.dashboard_text_and_buttons(db)[1] + notes.render(db)[1]
        else:
            rows = []
    except Exception as e:  # noqa: BLE001 - reported
        errors.append(f"{data}: {type(e).__name__}: {e}")
        rows = []
    waiting += [b["callback_data"] for row in rows for b in row
                if re.match(r"(np|cnotices|cstat|cdash):|n:\d+$", b.get("callback_data", ""))]
print(json.dumps({"rang": rang, "open": {i["dedupe_key"]: i["section"] for i in notes.open_items(db)},
                  "pages": len(seen), "started": started, "errors": errors}, ensure_ascii=False))
