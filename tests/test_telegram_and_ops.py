import logging

import pytest

from src.ops import SecretMasker, _MaskingFilter
from src.telegram_bot import TelegramApprovalBot
from tests.telegram_stand_in import card_text


def test_wait_never_auto_approves_when_unconfigured(db):
    db.create_run("r1", "01_topic")
    db.record_approval("r1", "01_topic")
    bot = TelegramApprovalBot(db=db, bot_token="", chat_id="")
    assert bot.wait_for_decision("r1", timeout_seconds=0.3, poll_interval=0.05) == "timeout"
    assert db.get_approval("r1")["decision"] == "pending"


def test_wait_picks_up_cli_decision(db):
    db.create_run("r1", "01_topic")
    db.record_approval("r1", "01_topic")
    bot = TelegramApprovalBot(db=db, bot_token="", chat_id="")
    assert db.update_approval_decision("r1", "approved", decided_by="cli")   # the review CLI's decision
    assert bot.wait_for_decision("r1", timeout_seconds=5) == "approved"


def test_unauthorized_click_is_ignored(db, monkeypatch, delivered_review):
    db.create_run("r1", "01_topic")
    db.record_approval("r1", "01_topic")
    delivered_review("r1", 1)
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    monkeypatch.setattr(bot, "_api", lambda method, **kw: {})
    monkeypatch.setattr(bot.review, "tap", lambda *a: pytest.fail("a stranger's tap reached the review"))
    bot._process_update({"update_id": 1, "callback_query": {
        "id": "q", "data": "v2.ok:1:0.s.x", "from": {"id": 999}, "message": {"chat": {"id": 555}, "message_id": 1}}},
        lambda c, a: pytest.fail("a stranger's tap was run"))
    assert db.get_approval("r1")["decision"] == "pending"


def test_a_cards_words_are_never_read_as_formatting():
    """A card's blocks are plain words to Telegram: nothing in them is read as formatting. What stands under a video is
    HTML, and there it is escaped."""
    from src import review_card
    assert "<b>x</b> & <script>" in card_text({"title": "<b>x</b> & <script>", "narration_script": "a<b"}, "r1")
    assert review_card.as_caption("a", [review_card.para("<script> & x")]) == "a\n&lt;script&gt; &amp; x"


def test_masker_hides_telegram_token_in_urls():
    msg = "HTTPSConnectionPool: Max retries exceeded with url: /bot123456:AAH-abcdefghijklmnopqrstuvwxyz_12/sendPhoto"
    assert "abcdefghij" not in SecretMasker().mask(msg)


def test_logging_filter_masks_configured_secret(monkeypatch):
    monkeypatch.setattr("src.config.UPLOAD_POST_API_KEY", "sk_live_supersecretvalue123")
    record = logging.LogRecord("t", logging.INFO, "", 0, "key=%s", ("sk_live_supersecretvalue123",), None)
    _MaskingFilter(SecretMasker()).filter(record)
    assert "supersecret" not in record.getMessage()


def test_placeholder_chat_id_is_not_an_approver():
    from src.config import _approver_ids
    assert _approver_ids("your_telegram_chat_id_here") == set()
    assert _approver_ids("123, 456 ,abc") == {"123", "456"}


def test_health_flags_chat_id_equal_to_bot_id(monkeypatch):
    from src import config
    from src.ops import PreFlightHealthChecker
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-real")
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "k"); monkeypatch.setattr(config, "UPLOAD_POST_USER", "u")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123456:ABCDEF")
    monkeypatch.setattr(config, "TELEGRAM_APPROVER_IDS", {"987654"})
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "123456")
    ok, msg = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "bot's own ID" in msg
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "987654")
    # QF-127: the licensed voice is ElevenLabs on a paid plan, not an Azure key
    from src.audio_engine import AudioEngine
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "k" * 20)
    monkeypatch.setattr(AudioEngine, "voice_quota", lambda self: {"tier": "starter"})
    assert PreFlightHealthChecker().check_live_credentials()[0]


def test_health_requires_a_licensed_voice(monkeypatch):
    from src import config
    from src.audio_engine import AudioEngine
    from src.ops import PreFlightHealthChecker
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-real")
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "k"); monkeypatch.setattr(config, "UPLOAD_POST_USER", "u")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123456:ABCDEF")
    monkeypatch.setattr(config, "TELEGRAM_APPROVER_IDS", {"987654"})
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "987654")
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "k" * 20)
    monkeypatch.setattr(AudioEngine, "voice_quota", lambda self: {"tier": "free"})
    ok, msg = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "licensed voice" in msg
    monkeypatch.setattr(AudioEngine, "voice_quota", lambda self: {"tier": "starter"})
    assert PreFlightHealthChecker().check_live_credentials()[0]


def test_health_requires_a_human_telegram_approver(monkeypatch):
    from src import config
    from src.ops import PreFlightHealthChecker
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "test")
    monkeypatch.setattr(config, "UPLOAD_POST_USER", "test")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123456:ABCDEF")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "987654")
    monkeypatch.setattr(config, "TELEGRAM_APPROVER_IDS", set())
    # QF-127: the licensed voice is ElevenLabs on a paid plan, not an Azure key
    from src.audio_engine import AudioEngine
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "k" * 20)
    monkeypatch.setattr(AudioEngine, "voice_quota", lambda self: {"tier": "starter"})
    ok, detail = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "TELEGRAM_APPROVER_IDS" in detail
    monkeypatch.setattr(config, "TELEGRAM_APPROVER_IDS", {"987654"})
    assert PreFlightHealthChecker().check_live_credentials()[0]


def test_timed_out_approval_can_be_reopened(db):
    db.create_run("r1", "01_topic")
    db.record_approval("r1", "01_topic")
    db.update_approval_decision("r1", "timeout", decided_by="system")
    assert db.reopen_approval("r1")
    assert db.get_approval("r1")["decision"] == "pending"
    db.update_approval_decision("r1", "approved", decided_by="cli")
    assert not db.reopen_approval("r1")  # only timeouts can be reopened


def test_a_notice_without_buttons_is_transient_and_one_with_buttons_stays(db, monkeypatch):
    # One live panel in the chat (operator, 2026-10-24): notices that ask nothing leave after six hours.
    from datetime import datetime, timezone
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    monkeypatch.setattr(bot, "_api", lambda method, **kw: {"message_id": 5})
    bot.notify("✅ Stories posted for a run")
    bot.notify("Confirm this went live?", buttons=[[{"text": "Yes", "callback_data": "pubok:1"}]])
    bot.notify("Kept on purpose", transient=False)
    bot.notify("Gone in a minute", transient=True, ttl_minutes=1)
    with db._conn() as conn:
        rows = conn.execute("SELECT text, kind, expires_at FROM alerts ORDER BY id").fetchall()
    kinds = [(r[0][:12], r[1]) for r in rows]
    assert kinds == [("✅ Stories po", "transient"), ("Confirm this", "persistent"), ("Kept on purp", "persistent"), ("Gone in a mi", "transient")]
    hours = (datetime.fromisoformat(rows[0][2]) - datetime.now(timezone.utc)).total_seconds() / 3600
    assert 5.9 < hours <= 6.0 and rows[1][2] is None
    minutes = (datetime.fromisoformat(rows[3][2]) - datetime.now(timezone.utc)).total_seconds() / 60
    assert 0.9 < minutes <= 1.0
