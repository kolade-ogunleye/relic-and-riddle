"""Standalone workers dispatch review taps for the whole chat and observe their own decision."""
import json
import time
from functools import cache
from types import SimpleNamespace

import pytest

from src import config
from tests.test_telegram_cards_v2 import offline_v2_bot, ready_v2_review


@pytest.fixture
def reviews(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    bot, calls = offline_v2_bot(db, monkeypatch)
    bot._last_maintenance = time.monotonic()
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    mids, initial = {}, {}
    for run_id in ("first", "second"):
        root = ready_v2_review(db, tmp_path, run_id, monkeypatch=monkeypatch, passing=True)
        payload = db.get_run(run_id)["script_payload"]
        mids[run_id] = bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, run_id)
        assert bot._is_v2_card(run_id, mids[run_id])
        initial[run_id] = next(kw["data"]["reply_markup"] for method, kw in reversed(calls) if method == "sendVideo")
    calls.clear()

    def update(number, run_id, action):
        @cache  # Redelivery of an update repeats the exact tap, even after the keyboard changes.
        def tapped():
            mid = mids[run_id]
            markup = next((kw["data"]["reply_markup"] for method, kw in reversed(calls)
                           if method.startswith("editMessage") and kw["data"].get("message_id") == mid
                           and "reply_markup" in kw["data"]), initial[run_id])
            data = next(b["callback_data"] for row in json.loads(markup)["inline_keyboard"] for b in row
                        if b["callback_data"].partition(":")[0] == action)
            return {"update_id": number, "callback_query": {
                "id": f"tap-{number}", "data": data, "from": {"id": 555},
                "message": {"message_id": mid, "chat": {"id": 555}},
            }}
        return tapped

    return bot, calls, update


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


def test_wait_on_first_records_and_answers_second_once(reviews, db, monkeypatch):
    bot, calls, update = reviews
    other = update(41, "second", "approve")
    states = poll_batches(bot, db, monkeypatch, [[other], [other, update(42, "first", "approve")]])
    assert bot.wait_for_decision("first", timeout_seconds=10, poll_interval=0) == "approved"
    assert states == [(None, "pending", "pending"), (42, "pending", "approved")]
    answers = [kw["data"]["callback_query_id"] for method, kw in calls if method == "answerCallbackQuery"]
    assert answers == ["tap-41", "tap-42"]
    assert db.get_approval("second")["decision"] == "approved"
    assert sum(method == "editMessageCaption" for method, _ in calls) == 2


def test_reject_prompt_and_keep_do_not_finish_a_wait(reviews, db, monkeypatch):
    bot, calls, update = reviews
    states = poll_batches(bot, db, monkeypatch, [
        [update(51, "first", "reject")], [update(52, "first", "keepit")], [update(53, "first", "approve")],
    ])
    result = bot.wait_for_decision("first", timeout_seconds=10, poll_interval=0)
    assert states == [(None, "pending", "pending"), (52, "pending", "pending"), (53, "pending", "pending")]
    assert result == db.get_approval("first")["decision"] == "approved"
    keyboards = [json.loads(kw["data"]["reply_markup"])["inline_keyboard"]
                 for method, kw in calls if method == "editMessageReplyMarkup"]
    assert any(b["callback_data"].startswith("rejres:") for row in keyboards[0] for b in row)
    assert any(b["callback_data"].startswith("approve:") for row in keyboards[1] for b in row)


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
            mid = bot.review.message()
            assert bot.review.view()["run"] == run_id
            data = next(b["callback_data"] for row in rows(chat, mid) for b in row
                        if b.get("callback_data", "").startswith(code + ":"))
            return {"update_id": number, "callback_query": {
                "id": f"panel-{number}", "data": data, "from": {"id": 7},
                "message": {"message_id": mid, "chat": {"id": 100}}}}
        return tapped

    # rc92: the approved card stays; your tap on Next opens the other review
    states = poll_batches(bot, db, monkeypatch, [[visible_tap(81, "second")], [visible_tap(82, "second", "rvp")],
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
