"""QF-34 (project review 2026-11-05, "Monetization and policy"): compliance fixes.

- The Graph token's expiry and the Graph API version's expiration date are watched (src/graph_watch.py): one
  Needs-you notice at 14 days and one more at 3 days, an unreadable date said once, and nothing held or blocked.
- Every YouTube credential is masked in a log line, the live YouTube Analytics access token included.
- The blocked-voice message names the real cause, the text-to-speech vendor's licence, not Meta's programme.
(The AI flag on photo posts was closed by QF-65a: tests/test_qf65a_ai_label.py.)
Every network call is a stand-in."""
import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src import config, graph_watch, youtube_analytics
from src.ops import SecretMasker, _MaskingFilter

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 1)


# ---------------------------------------------------------------- the YouTube credentials in the global masker

def test_the_live_youtube_access_token_is_masked_in_a_log_line(monkeypatch):
    monkeypatch.setitem(youtube_analytics._token, "value", "live-access-value-qf34-abcdef")
    record = logging.LogRecord("x", logging.WARNING, __file__, 1, "report refused for token %s",
                               ("live-access-value-qf34-abcdef",), None)
    _MaskingFilter(SecretMasker()).filter(record)
    assert "live-access-value-qf34-abcdef" not in record.getMessage()


@pytest.mark.parametrize("value", ["ya29.a0AfB_byC1d2e3f4g5h6i7j8k9", "1//0gAbCdEfGhIjKlMnOpQrStUvWx",
                                   "GOCSPX-AbCdEfGhIjKlMnOp"])
def test_a_youtube_credential_no_setting_names_is_masked_by_its_shape(value):
    assert value not in SecretMasker().mask(f"Google said: {value} was refused")


def test_every_youtube_setting_is_in_the_masker():
    names = {n for n in dir(config) if n.startswith("YOUTUBE_") and any(w in n for w in ("TOKEN", "SECRET", "CLIENT_ID", "KEY"))}
    assert names and names <= set(SecretMasker.SECRET_NAMES)


# ---------------------------------------------------------------- the blocked-voice message

def _blocked(monkeypatch, db, tmp_path, provider):
    from src.publisher import MetaPublisher
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", True)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("src.publisher._assert_recovery_unlocked", lambda: None)
    (tmp_path / "r1").mkdir(parents=True, exist_ok=True)
    (tmp_path / "r1" / "voice.json").write_text(json.dumps({"provider": provider, "licensed": False}), encoding="utf-8")
    db.create_run("r1", "01_topic")
    video, cover = tmp_path / "v.mp4", tmp_path / "c.jpg"
    video.write_bytes(b"0" * 10)
    cover.write_bytes(b"0")
    pub = MagicMock()
    pub.name, pub.platforms = "a", ("facebook", "instagram")
    envelope = {"run_id": "r1", "topic_id": "01_topic", "platforms": ["facebook", "instagram"],
                "media": {"video_path": str(video), "thumbnail_path": str(cover), "thumbnail_1x1_path": str(cover)},
                "metadata": {"title": "T", "caption": "Cap", "first_comment": "Q?", "is_ai_generated": True}}
    return MetaPublisher(db, [pub]).publish_reel(envelope, dry_run=False), pub


@pytest.mark.parametrize("provider,vendor", [("edge-tts", "edge-tts"), ("azure", "Azure Speech"),
                                             ("elevenlabs", "ElevenLabs")])
def test_the_blocked_voice_message_names_the_vendor_licence_not_meta(monkeypatch, db, tmp_path, provider, vendor):
    res, pub = _blocked(monkeypatch, db, tmp_path, provider)
    assert res["status"] == "blocked_unlicensed"
    pub.publish.assert_not_called()
    assert "Meta" not in res["error"] and "CMP" not in res["error"]
    assert "voice vendor's licence" in res["error"] and vendor in res["error"]


def test_the_blocked_voice_notice_names_the_vendor_licence_not_meta():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "Content Monetization Program" not in source
    assert "voice_licence.vendor_sentence(pub.get('provider'))" in source


# ---------------------------------------------------------------- the Graph dates watch

class Bot:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def notify(self, text, group=None, key=None):
        self.sent.append(text)
        return self.ok


def _debug(monkeypatch, expires: date | None, data_access: date | None = None, status=200, valid=True):
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers))
        stamp = lambda d: int(datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp()) if d else 0
        body = ({"data": {"is_valid": valid, "expires_at": stamp(expires), "data_access_expires_at": stamp(data_access)}}
                if status < 400 else {"error": {"code": 190, "message": "Session has expired"}})
        r = MagicMock(status_code=status, content=b"x")
        r.json.return_value = body
        return r
    monkeypatch.setattr(graph_watch.requests, "get", get)
    return calls


@pytest.fixture
def watched(monkeypatch):
    monkeypatch.setattr(config, "META_GRAPH_VERSION", "v26.0")    # no expiration date published (TBD)
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", "EAAG-test-token-qf34")


def test_a_token_is_warned_at_14_days_and_again_at_3_never_twice(monkeypatch, db, watched):
    expiry = TODAY + timedelta(days=20)
    _debug(monkeypatch, expiry)
    bot = Bot()
    said = {}
    for days_left in (20, 15, 14, 10, 4, 3, 1, 0, -2):
        said[days_left] = graph_watch.notify_due(db, bot, today=expiry - timedelta(days=days_left))
    assert [d for d, lines in said.items() if lines] == [14, 3]
    assert "expires in 14 day(s)" in said[14][0] and "expires in 3 day(s)" in said[3][0]
    assert len(bot.sent) == 2 and "nothing goes out there after that day" in bot.sent[0]


def test_a_token_that_never_expires_is_not_warned(monkeypatch, db, watched):
    _debug(monkeypatch, None)
    assert graph_watch.notify_due(db, Bot(), today=TODAY) == []


def test_the_data_access_date_is_watched_too(monkeypatch, db, watched):
    _debug(monkeypatch, None, data_access=TODAY + timedelta(days=5))
    lines = graph_watch.notify_due(db, Bot(), today=TODAY)
    assert lines == [f"Graph token (data access) expires in 5 day(s) ({(TODAY + timedelta(days=5)).isoformat()})"]


def test_a_refused_or_invalid_token_is_said_once_as_unknown(monkeypatch, db, watched):
    _debug(monkeypatch, None, status=400)
    bot = Bot()
    first = graph_watch.notify_due(db, bot, today=TODAY)
    assert len(first) == 1 and "Meta refused to inspect it" in first[0]
    assert "will not let this token inspect itself" in first[0]           # review F6: the permission case named
    assert graph_watch.notify_due(db, bot, today=TODAY + timedelta(days=1)) == []
    _debug(monkeypatch, None, valid=False)
    assert graph_watch.notify_due(db, bot, today=TODAY + timedelta(days=2)) == []   # still unknown: not said again


def test_the_configured_graph_version_is_read_against_its_published_expiration(monkeypatch, db):
    monkeypatch.setattr(config, "META_GRAPH_VERSION", "v20.0")   # Meta's table: expires September 24, 2026
    bot = Bot()
    assert graph_watch.notify_due(db, bot, today=date(2026, 9, 9)) == []
    assert graph_watch.notify_due(db, bot, today=date(2026, 9, 10)) == ["Graph API v20.0 expires in 14 day(s) (2026-09-24)"]
    assert graph_watch.notify_due(db, bot, today=date(2026, 9, 21)) == ["Graph API v20.0 expires in 3 day(s) (2026-09-24)"]
    assert graph_watch.notify_due(db, bot, today=date(2026, 9, 30)) == []


def test_a_version_not_on_the_table_is_said_once_as_unknown(monkeypatch, db):
    monkeypatch.setattr(config, "META_GRAPH_VERSION", "v99.0")
    bot = Bot()
    lines = graph_watch.notify_due(db, bot, today=TODAY)
    assert len(lines) == 1 and "not on record" in lines[0]
    assert graph_watch.notify_due(db, bot, today=TODAY) == []


def test_the_shipped_default_version_is_on_the_table():
    assert config.META_GRAPH_VERSION in graph_watch.GRAPH_VERSION_EXPIRES


def test_a_failed_delivery_is_said_again_at_the_next_check(monkeypatch, db, watched):
    _debug(monkeypatch, TODAY + timedelta(days=2))
    assert graph_watch.notify_due(db, Bot(ok=False), today=TODAY) == []
    assert len(graph_watch.notify_due(db, Bot(), today=TODAY)) == 1


def test_the_watch_never_raises_and_never_blocks_a_post(monkeypatch, db, watched):
    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(graph_watch.requests, "get", boom)
    bot = MagicMock()
    bot.notify.side_effect = RuntimeError("telegram down")
    assert graph_watch.notify_due(db, bot, today=TODAY) == []
    # no publishing path reads the watch: it can only notify
    for path in ("src/publisher.py", "src/release.py", "src/publishable.py"):
        assert "graph_watch" not in (ROOT / path).read_text(encoding="utf-8"), path


def test_the_daemon_schedules_the_watch():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "graph_watch.notify_due(coordinator.db, bot)" in source and "scheduler.add_job(graph_dates_check" in source


# ---------------------------------------------------------------- review round 1 (F1, F5, F6, F8, F9)

def test_a_failed_read_between_two_good_ones_repeats_nothing(monkeypatch, db, watched):
    """Review F1: the token expires on day 12; checks alternate between an answer and a network failure."""
    expiry = TODAY + timedelta(days=12)
    good = _debug(monkeypatch, expiry)
    good_get = graph_watch.requests.get

    def down(*a, **k):
        raise graph_watch.requests.ConnectionError("no route")
    bot = Bot()
    said = []
    for day in range(12):
        for get in (good_get, down):
            monkeypatch.setattr(graph_watch.requests, "get", get)
            said += graph_watch.notify_due(db, bot, today=TODAY + timedelta(days=day))
    assert said == [f"Graph token (access) expires in 12 day(s) ({expiry.isoformat()})",
                    f"Graph token (access) expires in 3 day(s) ({expiry.isoformat()})"]
    assert len(bot.sent) == 2 and good


def test_a_server_error_is_no_information_not_unknown(monkeypatch, db, watched):
    _debug(monkeypatch, None, status=503)
    assert graph_watch.notify_due(db, Bot(), today=TODAY) == []


def test_the_callers_token_goes_in_a_header_not_the_query(monkeypatch, db, watched):
    calls = _debug(monkeypatch, TODAY + timedelta(days=40))
    graph_watch.notify_due(db, Bot(), today=TODAY)
    _url, params, headers = calls[0]
    assert params == {"input_token": "EAAG-test-token-qf34"} and "access_token" not in params
    assert headers == {"Authorization": "Bearer EAAG-test-token-qf34"}


@pytest.mark.parametrize("line", ["output/run_1//abcdefghijklmnopqrstuvwxyz0123/master.mp4",
                                  "C:/tmp/a.1//abcdefghijklmnopqrstuvwxyz/b", "x-1//abcdefghijklmnopqrstuvwxyz"])
def test_a_path_with_a_doubled_slash_is_not_masked(line):
    assert SecretMasker().mask(line) == line


def test_an_unknown_voice_provider_reads_licence_unconfirmed():
    from src import voice_licence
    for provider in (None, "", "somevoice"):
        said = voice_licence.vendor_sentence(provider)
        assert "unconfirmed" in said and "does not allow" not in said
    assert "does not allow" in voice_licence.vendor_sentence("edge-tts")


def test_no_card_attributes_the_ai_label_to_meta_cmp():
    assert "CMP" not in (ROOT / "src/telegram_bot.py").read_text(encoding="utf-8")
