"""Step 4's screens (draw.py's tool): Home, the ring line, the review, its pages and its decided card.

    python screens_review.py <root of the code> <copy of the database> <folder with copies of the runs> <out folder>
"""
import logging
import pathlib
import shutil
import sys
import time
from types import SimpleNamespace

import draw
from chat import Bench, Chat, use

ROOT, DB, RUNS, OUT = (pathlib.Path(a).resolve() for a in sys.argv[1:5])
use(ROOT)
logging.basicConfig(level=logging.WARNING)
OUT.mkdir(parents=True, exist_ok=True)
work = OUT / "work.db"
shutil.copyfile(DB, work)

from datetime import UTC, datetime, timedelta  # noqa: E402

from main import PipelineCoordinator  # noqa: E402
from src import config, control, notice_conditions  # noqa: E402
from src import notifications as notes  # noqa: E402
from src.bot_identity import PRODUCTION_BOT_ID  # noqa: E402

DERINKUYU, NAZCA = "run_derinkuyu_underground_city_1798148063", "run_nazca_lines_runway_paradox_1798143997"
config.OUTPUT_DIR, config.TELEGRAM_BOT_TOKEN = RUNS, f"{PRODUCTION_BOT_ID}:made-up"
control.quota_lines = lambda q: []
short_of = []   # the copy has no pictures: only where a screen shows it
control.new_version_short = lambda db, run_id: short_of[0] if short_of else ""
notice_conditions._queue = lambda db: []   # only the reviews ring here
chat = Chat()
bench = Bench(work, chat, PRODUCTION_BOT_ID)
db, bot = bench.db, bench.bot
with db._conn() as c:   # only these two wait; the chat of the copy is empty
    for run in (DERINKUYU, NAZCA):
        master = next((RUNS / run).glob("*_master.mp4"))
        c.execute("UPDATE runs SET status='pending_approval', master_video_path=?, thumbnail_cover_path=? WHERE run_id=?",
                  (str(master), str(RUNS / run / "thumbnail_cover.jpg"), run))
    c.execute("UPDATE runs SET status='failed' WHERE status IN ('pending_approval','producing') AND run_id NOT IN (?,?)",
              (DERINKUYU, NAZCA))
    c.execute("DELETE FROM approvals WHERE run_id NOT IN (?,?)", (DERINKUYU, NAZCA))
    c.execute("UPDATE approvals SET decision='pending', telegram_message_id=NULL")
    c.execute("DELETE FROM telegram_cards")
    c.execute("DELETE FROM notifications")
    c.execute("DELETE FROM telegram_transport WHERE namespace NOT IN ('callback')")
    c.execute("DELETE FROM settings WHERE key LIKE 'telegram_%' OR key LIKE 'layout%' OR key LIKE 'ring%' OR key LIKE "
              "'push%' OR key LIKE 'panel%' OR key LIKE 'review-%' OR key LIKE 'run_mode:%' OR key LIKE 'regenerating:%'")
db.set_setting("layout-migrated", "1")
db.set_setting(control.RUNS_DRY_KEY, "false")
slot = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
control.set_paused(db, False) if hasattr(control, "set_paused") else db.set_setting(control.PAUSED_KEY, "false")
from src import publishable, release  # noqa: E402

real_record = publishable.card_record
publishable.card_record = lambda *a, **k: {**real_record(*a, **{**k, "posting": "slot"}), "slot": slot.isoformat(),
                                           "closes": (slot - timedelta(minutes=30)).isoformat()}
reports = {}
real_report = release.write_release_report


def report(run, dry_run=False):
    made = real_report(run, dry_run=False)
    if made:   # as the runs' own reports have it (this harness has no key to sign their facts with); one example finding
        blocked = run["run_id"] == NAZCA
        made["checks"] = [{**c, "status": "pass"} if not (blocked and c["name"] == "visual_checks") else {
            **c, "status": "fail", "detail": "The cover says \u201cPeru's Hummingbird\u201d, but its picture shows the figure called "
            "The Tree."} for c in made["checks"]]
        made["status"] = "fail" if blocked else "pass"
        from src.atomic_files import write_json
        write_json(pathlib.Path(run["master_video_path"]).parent / "release_report.json", made)
    return made


release.write_release_report = report
paper = draw.Paper(chat)
shots = []


def nav():
    return bot.review.message() or int(db.get_setting("telegram_dashboard_id"))


def open_(clip="clip"):
    v = bot.review.view()
    return [v["mid"]] + ([v["video"]] if v.get("video") else [])


def show(title, mids, clip=""):
    shots.append(draw.screen(paper, title, mids, clip))


kick, bot.layout.kick = bot.layout.kick, lambda: None
from src import post_schedule  # noqa: E402

closes = post_schedule.review_closes(datetime.now(UTC)).timestamp()   # as main gives it
for run in (DERINKUYU, NAZCA):
    record = PipelineCoordinator._recredited(SimpleNamespace(db=db), db.get_run(run))   # as "Open it again" does
    sent = bot.send_approval_request(RUNS / run / "review_proxy.mp4", RUNS / run / "thumbnail_cover.jpg",
                                     record["script_payload"], run)
    assert sent, run
    with db._conn() as c:
        c.execute("UPDATE approvals SET expires_at=? WHERE run_id=?", (closes, run))


def nazca(decision):
    with db._conn() as c:
        c.execute("UPDATE approvals SET decision=? WHERE run_id=?", (decision, NAZCA))


nazca("cancelled")                       # first one alone
bot.layout.kick = kick
bot.layout.take()
notice_conditions.sync(db)
bot.layout.tick(force=True)
bot.show_dashboard()
bot.layout.tick(force=True)
ring = next(m for m, v in chat.messages.items() if "🔔" in (v.get("text") or "") and "rvshow" in str(v.get("reply_markup")) and "need you" not in v["text"])
show("1. The ring line, with its button", [ring])
show("2. Home, one review waits", [nav()])
said = bench.tap(chat.rows(ring)[0][0]["callback_data"], ring)
view = bot.review.view()
assert view.get("video"), (said, view)
show("3. The review, its top", [view["mid"]], "clip top")
show("4. The review as it opens", [view["mid"], view["video"]], "clip")
whole = [draw.screen(paper, "The whole review", [view["mid"], view["video"]])]
compare = [draw.screen(paper, f"As it opens, {h} px of chat", [view["mid"], view["video"]], "clip", h) for h in (640, 700)]
bench.press("Edit text")
show("5. Edit text", open_(), "clip")
bench.press("Back to the review")
bench.press("Reject")
show("6. Reject: the reasons", open_(), "clip")
bench.press("Keep it")
bench.press("New version")
show("7. New version: the reasons", open_(), "clip")
bench.press("Keep it")
short_of.append("Has 5, needs at least 9 usable pictures; 13 held back for rights (share-alike)")
bench.press("New version")
show("7b. It cannot be made now (an example)", open_(), "clip")
short_of.clear()
bench.press("Back to the review")
nazca("pending")
bot.review.draw()
show("8. Two reviews wait", open_(), "clip")
bench.press("Next:")
show("9. Blocked (the finding is an example)", open_(), "clip")
show("10. ... and its card above, the top", [nav()], "clip top")
bench.press("Next:")
bot.review.clock = lambda: time.time() + 5
sys.modules["src.review_panel"].APPROVE_STILL_SECONDS = -1
said = bench.press("Approve")
assert "Approved" in said, said
show("11. Just approved: Undo on the card", open_(), "clip")
bench.press("Dashboard")
notice_conditions.sync(db)
bot.layout.tick(force=True)
bot.layout.redraw()
pinned = db.get_telegram_card("layout:notifications")["message_id"]
show("12. The pinned card after it", [pinned])
print(draw.sheet(compare, OUT, "as-it-opens", 890))
print(draw.sheet(whole, OUT, "whole-card", 442))
print(draw.sheet(shots, OUT, "sheet-review", 2130), len(chat.messages), "messages left")
