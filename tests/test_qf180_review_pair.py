"""V2 delivery, decision semantics and alert recovery through the Telegram HTTP boundary."""
import json
from types import SimpleNamespace

import pytest

from src import config, telegram_bot
from src.telegram_bot import TelegramApprovalBot, v2_card_decision
from src.telegram_state import card_matches, get, put
from tests.test_telegram_cards_v2 import ready_v2_review


class ReviewWire:
    def __init__(self):
        self.calls = []
        self.sent = []
        self.fail_alert = False
        self.fail_rich = False
        self.before_alert = None
        self.before_rich = None

    def __call__(self, url, *, data, **kwargs):
        method = url.rsplit("/", 1)[1]
        self.calls.append((method, data))
        status, result = 200, True
        if method == "sendRichMessage" and self.before_rich:
            before, self.before_rich = self.before_rich, None
            before()
        if method == "sendRichMessage" and self.fail_rich:
            status = 503
        if method == "sendMessage" and data.get("message_thread_id") == config.TELEGRAM_TOPICS["needs"]:
            if self.before_alert:
                self.before_alert()
            if self.fail_alert:
                status = 503
        if status == 200 and method in {"sendVideo", "sendRichMessage", "sendMessage", "sendMediaGroup"}:
            count = len(json.loads(data["media"])) if method == "sendMediaGroup" else 1
            sent = []
            for _ in range(count):
                mid = len(self.sent) + 101
                self.sent.append((method, mid))
                sent.append({"message_id": mid})
            result = sent if method == "sendMediaGroup" else sent[0]
        return SimpleNamespace(status_code=status, ok=status == 200, headers={"content-type": "application/json"},
                               json=lambda: {"ok": status == 200, "result": result})

    def keyboard(self):
        visible = {"sendVideo", "editMessageReplyMarkup", "editMessageCaption"}
        markup = next(data["reply_markup"] for name, data in reversed(self.calls)
                      if name in visible and "reply_markup" in data)
        return [b["callback_data"] for row in json.loads(markup)["inline_keyboard"] for b in row]

    def tap(self, bot, mid, action):
        data = next(button for button in self.keyboard() if button.partition(":")[0] == action)
        return bot._handle_callback({"id": action, "data": data, "from": {"id": 555},
                                     "message": {"message_id": mid, "chat": {"id": 555}}})


@pytest.fixture
def pair(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10)
    wire = ReviewWire()
    monkeypatch.setattr(telegram_bot, "_post", wire)
    root = ready_v2_review(db, tmp_path, "pair", monkeypatch=monkeypatch, passing=True)
    payload = db.get_run("pair")["script_payload"]

    def new_bot():
        client = TelegramApprovalBot(db=db, bot_token="offline", chat_id="555", approver_ids={"555"})
        monkeypatch.setattr(client, "_queue_navigation", lambda work: work() or True)
        return client

    bot = new_bot()

    def send():
        return bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, "pair")

    return wire, bot, send, new_bot


def test_all_review_ids_and_controls_are_committed_before_the_alert(pair, db):
    wire, _, send, _ = pair
    visible = []

    def inspect():
        mids = get(db, "review-messages", "pair")
        card = db.get_telegram_card("review:pair") or {}
        visible.append((list(mids), db.get_approval("pair")["telegram_message_id"], card.get("card_kind"),
                        [get(db, "message-run", f"555:{mid}") for mid in mids],
                        [card_matches(db, "pair", mid) for mid in mids], get(db, "review-cover", "pair")))

    wire.before_alert = inspect
    assert send() == 101
    assert visible == [([101, 102], 101, "review_pair", ["pair", "pair"], [True, True], 101)]
    assert wire.sent == [("sendVideo", 101), ("sendRichMessage", 102), ("sendMessage", 103)]
    assert get(db, "review-need-notice", "pair") == 103


def test_alert_503_preserves_reject_reasons_and_approval_grace(pair, db):
    wire, bot, send, _ = pair
    wire.fail_alert = True
    try:
        delivered = send()
    except RuntimeError:
        delivered = None   # an acknowledged video stays tappable even if its sender raises
    mid = next(mid for method, mid in wire.sent if method == "sendVideo")

    assert wire.tap(bot, mid, "reject") == "reject_prompt"
    assert db.get_approval("pair")["decision"] == "pending"
    assert any(button.startswith("keepit:") for button in wire.keyboard())
    assert any(button.startswith("rejres:") for button in wire.keyboard())
    assert wire.tap(bot, mid, "keepit") == "kept"
    assert wire.tap(bot, mid, "approve") == "approved"
    assert v2_card_decision(db, "pair", db.get_approval("pair"))
    assert [button.partition(":")[0] for button in wire.keyboard()] == ["undoappr", "cdash"]   # with its one 🏠
    assert wire.tap(bot, mid, "undoappr") == "undone"
    assert db.get_approval("pair")["decision"] == "pending"
    assert delivered == mid


def test_restart_retries_only_the_alert_once(pair, db):
    wire, _, send, new_bot = pair
    # Re-sending a historic review reuses the card-store key for a fresh delivery.
    db.put_telegram_card("review:pair", config.TELEGRAM_TOPICS["reviews"], 20, "review_pair",
                         {"run_id": "pair", "video_mid": 20, "card_mid": 21, "status": "waiting"})
    with db._conn() as conn:
        conn.execute("UPDATE telegram_cards SET created_at='2000-01-01', updated_at='2000-01-01'")
    wire.fail_alert = True
    assert send() == 101
    assert wire.sent == [("sendVideo", 101), ("sendRichMessage", 102)]
    wire.fail_alert = False
    restarted = new_bot()
    restarted.reap_decided_reviews()
    restarted.reap_decided_reviews()
    assert wire.sent == [("sendVideo", 101), ("sendRichMessage", 102), ("sendMessage", 103)]
    assert get(db, "review-need-notice", "pair") == 103


def test_cleanup_keeps_a_pair_reopened_after_its_snapshot(pair, db, monkeypatch):
    wire, bot, send, _ = pair
    mid = send()
    assert wire.tap(bot, mid, "approve") == "approved"
    list_cards = db.list_telegram_cards

    def undo_after_read(**filters):
        cards = list_cards(**filters)
        assert wire.tap(bot, mid, "undoappr") == "undone"
        return cards

    monkeypatch.setattr(db, "list_telegram_cards", undo_after_read)
    assert bot.reap_decided_reviews(max_hours=0) == 0
    assert db.get_telegram_card("review:pair")["payload"]["status"] == "waiting"
    assert not any(method == "deleteMessages" for method, _ in wire.calls)


def test_rich_fallback_tracks_the_video_card_and_full_copy_reply(pair, db, monkeypatch):
    wire, _, send, _ = pair
    wire.fail_rich = True
    monkeypatch.setattr(telegram_bot, "needs_publish_reply", lambda *_: True)
    monkeypatch.setattr(telegram_bot, "detail_messages", lambda _: ["Full copy"])
    mid = send()
    assert wire.sent == [("sendVideo", 101), ("sendMessage", 102), ("sendMessage", 103)]
    assert mid == db.get_approval("pair")["telegram_message_id"] == 102
    mids = get(db, "review-messages", "pair")
    assert set(mids) == {101, 102, 103}
    assert all(get(db, "message-run", f"555:{sent}") == "pair" for sent in mids)


def test_preupgrade_alert_failure_recovers_pair_semantics_from_both_bound_ids(pair, db):
    wire, bot, send, _ = pair
    mid = send()
    # These are the writes the older sender missed when its alert raised.
    db.delete_telegram_card("review:pair")
    put(db, "review-need-notice", "pair", None)
    old = {"id": "old", "data": f"reject:{db.run_key('pair')}", "from": {"id": 555},
           "message": {"message_id": mid, "chat": {"id": 555}}}
    assert bot._handle_callback(old) is None
    assert db.get_approval("pair")["decision"] == "pending"
    assert db.get_telegram_card("review:pair")["payload"]["video_mid"] == mid
    assert get(db, "review-need-notice", "pair") == {"pending": mid}
    assert wire.tap(bot, mid, "reject") == "reject_prompt"
    assert wire.tap(bot, mid, "keepit") == "kept"
    assert wire.tap(bot, mid, "approve") == "approved"
    db.delete_telegram_card("review:pair")   # A worker resuming an older decision must also honor its grace.
    assert v2_card_decision(db, "pair", db.get_approval("pair"))
    assert wire.tap(bot, mid, "undoappr") == "undone"


def test_preupgrade_fallback_with_two_ids_keeps_its_plain_card_semantics(pair, db):
    wire, bot, send, _ = pair
    wire.fail_rich = True
    mid = send()
    video = next(sent for method, sent in wire.sent if method == "sendVideo")
    put(db, "review-messages", "pair", [video, mid])   # the old fallback's exact cleanup list
    with db._conn() as conn:   # ... on a card delivered before layouts were recorded (its buttons name no revision)
        conn.execute("DELETE FROM telegram_transport WHERE namespace='review-kind'")
    assert not bot._is_v2_card("pair", mid)
    tap = {"id": "plain", "data": f"reject:{db.run_key('pair')}", "from": {"id": 555},
           "message": {"message_id": mid, "chat": {"id": 555}}}
    assert bot._handle_callback(tap) == "rejected"
    assert db.get_telegram_card("review:pair") is None


def test_slower_delivery_cannot_replace_the_newer_pair(pair, db):
    wire, _, send, _ = pair
    newer = []
    wire.before_rich = lambda: newer.append(send())
    assert send() is None
    assert len(newer) == 1
    assert db.get_approval("pair")["telegram_message_id"] == newer[0]
    assert db.get_telegram_card("review:pair")["message_id"] == newer[0]
    assert get(db, "review-messages", "pair")[0] == newer[0]
    assert sum(method == "sendMessage" for method, _ in wire.sent) == 1
