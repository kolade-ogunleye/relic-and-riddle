"""rc84 Group 1, item 5: every operator tap on the panels is written to the audit log, as the navigator's taps are.

In the clean chat the poll loop hands the review panel's taps (rv*), the pinned notifications panel's (n, np, nall,
nundo) and the progress panel's (pstop, pkeep, pstopok) to their panels before _process_update, where the only
callback audit is written; so 🛡 Activity ("what the operator did, with times") had no Approve, Reject, Dismiss or
Cancel run (production audit_log: 0 rv*/n* rows despite 12 approvals)."""
import time

import pytest

from src import config
from src.control import audit_action_name


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _bot(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot
    from src.telegram_state import initialize
    initialize(db)
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    updates, handled = [], []
    bot._api = lambda method, **kw: list(updates) if method == "getUpdates" else {"message_id": 900}
    bot._offset = 0
    monkeypatch.setattr(bot, "_dispatch_tap", lambda cq, settled, work: work() and False)
    monkeypatch.setattr(bot, "_notifications_tap", lambda cq, handler: handled.append(cq["data"]))
    monkeypatch.setattr(bot, "_progress_tap", lambda cq: handled.append(cq["data"]))
    monkeypatch.setattr(bot.review, "tap", lambda cq, handler=None: handled.append(cq["data"]))
    monkeypatch.setattr(bot, "_answer_callback", lambda *a, **k: None)

    def tap(data, update_id, sender=555):
        updates[:] = [{"update_id": update_id, "callback_query": {
            "id": f"q{update_id}", "data": data, "from": {"id": sender, "username": "op"},
            "message": {"message_id": 70, "chat": {"id": 555}, "date": int(time.time()), "text": "x"}}}]
        bot.poll_once(lambda a, t: "", review_wait=True)
        updates.clear()
    return bot, tap, handled


PANEL_TAPS = ["rva:12", "rvr:12", "rvs:12:facts", "rvua:12", "n:5", "n:5:x", "n:5:l1", "np:2", "nall:tok",
              "nundo:tok", "pstop:run_a", "pkeep:run_a", "pstopok:run_a"]


def test_every_panel_tap_is_in_the_audit_log(db, monkeypatch):
    bot, tap, handled = _bot(db, monkeypatch)
    for n, data in enumerate(PANEL_TAPS, start=1):
        tap(data, n)
    assert handled == PANEL_TAPS                                   # each was still acted on by its panel
    rows = list(reversed(db.list_audit_logs(limit=50)))
    assert [r["payload"] for r in rows] == PANEL_TAPS
    assert {r["action"] for r in rows} == {"callback_query"} and {r["status"] for r in rows} == {"allowed"}
    assert {r["username"] for r in rows} == {"op"}


def test_a_stranger_s_panel_tap_is_logged_as_denied_and_not_acted_on(db, monkeypatch):
    bot, tap, handled = _bot(db, monkeypatch)
    tap("rva:12", 1, sender=999)
    tap("n:5:x", 2, sender=999)
    tap("pstopok:run_a", 3, sender=999)
    assert handled == []
    assert [r["status"] for r in db.list_audit_logs(limit=10)] == ["denied"] * 3


def test_activity_names_the_panel_taps():
    assert audit_action_name("rva:12") == "Approve & post"
    assert audit_action_name("rvr:12") == "Reject"
    assert audit_action_name("rvua:12") == "Undo decision"
    assert audit_action_name("n:5:x") == "Dismiss notification"
    assert audit_action_name("n:5:l7") == "Later"
    assert audit_action_name("n:5") == "Open notification"
    assert audit_action_name("pstopok:run_a") == "Cancel run"
    assert audit_action_name("nall:tok") == "Dismiss all info"


def test_book_again_from_its_item_is_named_in_activity(tmp_path, monkeypatch):
    """rc83's ⏭ Book again on a "Not posted" item is tapped as n:<item>:<ref> (a hash, "Notification button"); the
    action it runs on the dashboard is audited as its own tap (_dispatch_in_dashboard -> _audit_tap), and Activity
    names it as the Posting screen's button says it, never the pending booking's "Move a booking" alone."""
    from src import notifications
    from src.control import make_command_handler
    from tests import test_r5_integration as r5
    from tests import test_r5_approved_copy_posts as item4
    from tests import test_ui01a_notifications_panel as ui01a
    db, run_dir = r5.qf43.review.__wrapped__(tmp_path)
    coordinator, reel = item4._blocked_reel(db, run_dir, monkeypatch)
    bot, _fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    item = r5._not_posted_item(db, bot, reel)
    again = next(a for a in item["actions"] if a["text"].startswith("⏭ Book again"))
    # ui01a.tap hands the n: tap to the panel past the poll loop's own audit (test_every_panel_tap_is_in_the_audit_log)
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(again)}", r5._handler(coordinator, db))
    assert [r["payload"] for r in db.list_audit_logs(limit=10)] == [again["callback_data"]]
    row = next(r for r in db.list_audit_logs(limit=10) if r["payload"] == again["callback_data"])
    assert row["action"] == "callback_query" and row["payload"].startswith(f"movepost:{reel}:")
    assert audit_action_name(row["payload"]) == "Next free slot / Book again"
    activity = make_command_handler(db, lambda: None, lambda: "")("audit", "5")
    assert "(<i>button</i>) → Next free slot / Book again <code>movepost:" in activity, activity

