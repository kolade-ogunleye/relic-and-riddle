"""Standalone workers dispatch review taps for the whole chat and observe their own decision."""
import time
from types import SimpleNamespace

import pytest

from src import config


def poll_batches(bot, db, monkeypatch, batches):
    api = bot._api
    states = []
    batches = iter(batches)

    def poll(method, **kw):
        if method != "getUpdates":
            return api(method, **kw)
        states.append((kw["data"].get("offset"), db.get_approval("first")["decision"],
                       db.get_approval("second")["decision"]))
        batch = next(batches, None)
        if batch is None:
            pytest.fail("The terminal tap was dispatched and the worker polled again.")
        return [tap() for tap in batch]

    monkeypatch.setattr(bot, "_api", poll)
    return states


def test_standalone_panel_decides_visible_runs_in_order_with_navigation_busy(db, tmp_path, monkeypatch):
    from tests.test_ui01e_review_panel import a_review, deliver, make_bot, rows

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, chat = make_bot(db, monkeypatch)
    for run_id in ("second", "first"):
        root, payload = a_review(db, tmp_path, monkeypatch, run_id)
        deliver(bot, db, root, payload, run_id)
    db.set_setting(bot.LAST_POLL_KEY, str(time.time() - 3600))
    bot._heard_at = time.time()   # polling already: rc92's number for a started bot has its own tests
    bot._last_maintenance = time.monotonic()
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: False)

    def visible_tap(number, run_id, code="v2.ok"):
        def tapped():
            mid = bot.review.board()
            assert bot.review.view()["run"] == run_id
            data = next(b["callback_data"] for row in rows(chat, mid) for b in row
                        if b.get("callback_data", "").startswith(code + ":"))
            return {"update_id": number, "callback_query": {
                "id": f"panel-{number}", "data": data, "from": {"id": 7},
                "message": {"message_id": mid, "chat": {"id": 100}}}}
        return tapped

    # rc92: the approved card stays; your tap on Next opens the other review
    states = poll_batches(bot, db, monkeypatch, [[visible_tap(81, "second")], [visible_tap(82, "second", "rvshow")],
                                                 [visible_tap(83, "first")]])
    assert bot.wait_for_decision("first", timeout_seconds=10, poll_interval=0) == "approved"
    assert states == [(None, "pending", "pending"), (82, "pending", "approved"), (83, "pending", "approved")]
    assert [data["callback_query_id"] for method, data in chat.calls if method == "answerCallbackQuery"] == [
        "panel-81", "panel-82", "panel-83"]


@pytest.mark.parametrize("outcome", ["reject_prompt", "kept", "pending", "rejected"])
def test_settlement_requires_this_runs_saved_terminal_decision(db, outcome):
    from main import PipelineCoordinator
    topic = db.list_all_topics()[0]["id"]
    db.create_run("open", topic)
    db.update_run("open", "pending_approval")
    db.record_topic_status(topic, "in_production", run_id="open")
    db.record_approval("open", topic, 8)
    coordinator = PipelineCoordinator.__new__(PipelineCoordinator)
    coordinator.db = db
    coordinator.topic_engine = SimpleNamespace(record_status=db.record_topic_status)
    coordinator._settle_decision("open", topic, outcome)
    assert db.get_run("open")["status"] == "pending_approval"
    assert db.get_approval("open")["decision"] == "pending"
    assert db.get_topic_by_id(topic)["status"] == "in_production"
