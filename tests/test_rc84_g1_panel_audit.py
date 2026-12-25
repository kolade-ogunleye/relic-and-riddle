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


PANEL_TAPS = ["v2.ok:12", "rvr:12", "rvs:12:facts", "rvua:12", "n:5", "n:5:x", "n:5:l1", "np:2", "nall:tok",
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
    tap("v2.ok:12", 1, sender=999)
    tap("n:5:x", 2, sender=999)
    tap("pstopok:run_a", 3, sender=999)
    assert handled == []
    assert [r["status"] for r in db.list_audit_logs(limit=10)] == ["denied"] * 3


def test_activity_names_the_panel_taps():
    assert audit_action_name("v2.ok:12") == "Approve & post"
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


def _polled(bot, fake, monkeypatch):
    """The operator's taps as the clean chat's poll loop receives them: written to the audit log there, then handed to
    the notifications panel (run in place of the tap worker)."""
    updates = []
    monkeypatch.setattr(bot, "_api",
                        lambda method, **kw: list(updates) if method == "getUpdates" else fake(method, **kw))
    monkeypatch.setattr(bot, "_dispatch_tap", lambda cq, settled, work: work() and False)
    monkeypatch.setattr(bot, "_answer_callback", lambda *a, **k: None)
    count = iter(range(1, 100))

    def tap(data, message_id, handler):
        n = next(count)
        updates[:] = [{"update_id": n, "callback_query": {
            "id": f"q{n}", "data": data, "from": {"id": 7, "username": "op"},
            "message": {"message_id": message_id, "chat": {"id": 100}, "date": int(time.time()), "text": "x"}}}]
        bot.poll_once(handler, review_wait=True)
        updates.clear()
    return tap


def test_back_to_the_notification_writes_only_the_operator_s_taps(db, monkeypatch):
    """📋 Details then ← Notification: the dashboard's redraw to the screen it showed before (cposts:, else cdash:) is
    the bot's, not a tap; Activity had a Dashboard row the operator never tapped (rows n:1:<ref>, cpost:1, n:1,
    cdash:)."""
    from src import notifications
    from tests import test_rc84_g1_details_back as back
    bot, fake, dash, item = back._setup(db, monkeypatch)
    tap = _polled(bot, fake, monkeypatch)
    panel = 101   # the pinned notifications panel
    details = f"n:{item['id']}:{notifications.action_ref({'callback_data': 'chist:r'})}"
    tap(details, panel, back.handler)
    notifications.set_view(db)   # meanwhile the panel went back to its list
    tap(f"n:{item['id']}", dash, back.handler)
    assert notifications.view(db).get("item") == item["id"]           # ← Notification still did its work
    assert back._drawn(fake, dash)[0] == "<b>screen cposts:</b>"
    rows = list(reversed(db.list_audit_logs(limit=20)))
    # each tap once, and the action Details ran on the dashboard (named as its action); no cposts:/cdash: redraw row
    assert [r["payload"] for r in rows] == [details, "chist:r", f"n:{item['id']}"]
    assert {r["status"] for r in rows} == {"allowed"}


def test_back_with_no_screen_before_writes_no_dashboard_row(db, monkeypatch):
    """The redraw falls back to the Dashboard (cdash:) when what it showed before is not known: still no row."""
    from src import notifications
    from tests import test_rc84_g1_details_back as back
    bot, fake, dash, item = back._setup(db, monkeypatch)
    mid = bot._current_panel(dash)
    bot._panel_trail[mid], bot._panel_screen[mid] = [], None
    tap = _polled(bot, fake, monkeypatch)
    details = f"n:{item['id']}:{notifications.action_ref({'callback_data': 'chist:r'})}"
    tap(details, 101, back.handler)
    notifications.set_view(db)
    tap(f"n:{item['id']}", dash, back.handler)
    assert bot._panel_screen[mid] == "cdash:"
    assert [r["payload"] for r in reversed(db.list_audit_logs(limit=20))] == [details, "chist:r", f"n:{item['id']}"]


def test_the_redraw_is_not_audited_but_its_sender_is_still_checked(db, monkeypatch):
    """The skipped row changes nothing else: _audit_tap still answers whether the sender may act."""
    from tests import test_ui01a_notifications_panel as ui01a
    bot, _fake = ui01a.make_bot(db, monkeypatch)
    msg = {"message_id": 60, "chat": {"id": 100}}
    assert bot._audit_tap({"id": "a", "from": {"id": 7}, "message": msg, "data": "cdash:", "_synthetic": True})
    assert not bot._audit_tap({"id": "b", "from": {"id": 999}, "message": msg, "data": "cdash:", "_synthetic": True})
    assert db.list_audit_logs(limit=10) == []


def test_book_again_from_its_item_writes_its_tap_and_its_action_once_each(tmp_path, monkeypatch):
    """Through the poll loop: the item's button (n:<item>:<ref>) and the action it ran on the dashboard
    (movepost:<id>:<rev>, named in Activity), nothing else."""
    from src import notifications
    from tests import test_r5_integration as r5
    from tests import test_r5_approved_copy_posts as item4
    from tests import test_ui01a_notifications_panel as ui01a
    db, run_dir = r5.qf43.review.__wrapped__(tmp_path)
    coordinator, reel = item4._blocked_reel(db, run_dir, monkeypatch)
    bot, fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    item = r5._not_posted_item(db, bot, reel)
    again = next(a for a in item["actions"] if a["text"].startswith("⏭ Book again"))
    tap = _polled(bot, fake, monkeypatch)
    pressed = f"n:{item['id']}:{notifications.action_ref(again)}"
    tap(pressed, 101, r5._handler(coordinator, db))
    payloads = [r["payload"] for r in reversed(db.list_audit_logs(limit=10))]
    assert payloads == [pressed, again["callback_data"]] and payloads[1].startswith(f"movepost:{reel}:")

