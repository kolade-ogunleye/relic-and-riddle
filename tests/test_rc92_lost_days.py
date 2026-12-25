"""rc92 messages, after the independent review: no day without a new video ends in silence. The daily run that could not
begin (B3) or found another run still going (B5), and a batch that stopped (M1). Offline: main.py's daemon as it starts,
with the stand-ins of test_rc_regenqueue."""
import html
from datetime import UTC, datetime, timedelta

import pytest
from test_rc_regenqueue import _daemon

import main
from src import config, control, notifications as notes, today

NOW = datetime.now(UTC)


@pytest.fixture
def day(db, tmp_path, monkeypatch):
    """The daemon with the real panel behind its messages; the daily run was due ten minutes ago."""
    monkeypatch.setattr(config, "TIMEZONE", "UTC")
    monkeypatch.setattr("src.today.due_time", lambda db_, now: NOW - timedelta(minutes=10))
    monkeypatch.setattr("src.today.start_until", lambda db_, due: day.until)

    def start(during):
        monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)   # the stand-in bot has no panel to close
        day.daemon = _daemon(db, monkeypatch, during, db.list_all_topics()[0]["id"])
        monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)

        def notify(text, *a, **k):
            fields = {name: k[name] for name in ("key", "section", "replace", "matter", "run", "actions") if name in k}
            emoji, title, subject, body = notes.parse(text)
            section = fields.pop("section", notes.NEEDS if k.get("group") == "needs" else notes.INFO)
            notes.post(db, section, fields.pop("key", ""), title, body, emoji=emoji, subject=subject, **fields)
        main.PipelineCoordinator().telegram_bot.notify = notify
        day.daemon.jobs.clear()
        return day.daemon
    day = type("Day", (), {"until": NOW + timedelta(hours=3)})()
    day.start, day.db = start, db
    return day


def _rang(db, key):
    """The item of this key when it asks to ring, its ring then counted as heard."""
    items = [i for i in notes.pending_pushes(db) if i["dedupe_key"] == key]
    notes.clear_pushes(db, [i["id"] for i in items])
    return items[0] if items else None


def _run(db, run_id, status, made=NOW):
    db.create_run(run_id, db.list_all_topics()[0]["id"], content_format="reel")
    db.update_run(run_id, status)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ? WHERE run_id = ?", (made.isoformat(), run_id))


# ------------------------------------------------------------------ B3: it ended before it had a record
@pytest.mark.parametrize(("result", "why"), [
    ({"status": "failed", "error": "OSError: no space left <on device>"}, "No space left <on device>"),
    ({"status": "paused", "reason": "reel is not in VIDEO_FORMATS"}, "Reel is not in VIDEO_FORMATS")])
def test_a_daily_run_that_ends_before_its_record_rings_no_video(day, result, why):
    day.start(lambda captured: dict(result)).run(content_format="dual")
    item = _rang(day.db, "no-video")
    assert item["title"] == "No video today" and html.escape(why) in item["body"]
    assert item["actions"][-1]["callback_data"] == "qrefresh:"
    assert today.refused_since(day.db, NOW.timestamp() - 60).endswith(why + ".")


def test_a_daily_run_whose_worker_could_not_be_started_rings(day):
    def during(captured):
        raise OSError("the paging file is too small")
    day.start(during).run(content_format="dual")
    assert "The paging file is too small" in _rang(day.db, "no-video")["body"]


def test_a_failed_run_that_has_a_record_speaks_for_itself(day):
    def during(captured):
        _run(day.db, "r1", "failed", made=datetime.now(UTC))
        return {"status": "failed", "error": "x"}
    day.start(during).run(content_format="dual")
    assert not notes.has_key(day.db, "no-video")


def test_a_topic_set_aside_does_not_speak_for_the_next_one(day):
    """The first topic had too few facts, "the next topic starts", and that one failed before its record."""
    def during(captured):
        _run(day.db, "r1", "failed", made=datetime.now(UTC))
        notes.post(day.db, notes.INFO, "fact-starved-next:r1", "Too few facts", "The next topic starts now.")
        return {"status": "failed", "error": "RuntimeError: no pictures"}
    day.start(during).run(content_format="dual")
    assert "No pictures" in _rang(day.db, "no-video")["body"]


def test_a_run_you_asked_for_that_did_not_begin_says_so(day):
    day.start(lambda captured: {"status": "failed", "error": "OSError: no space left"}).run(manual=True)
    assert "No space left" in _rang(day.db, "rerender-refused")["body"] and not notes.has_key(day.db, "no-video")


def test_a_pause_during_the_wait_is_the_operators_own(day, monkeypatch):
    daemon = day.start(lambda captured: monkeypatch.setattr(main, "is_paused", lambda db: True) or {"status": "paused"})
    daemon.run(content_format="dual")
    assert not notes.has_key(day.db, "no-video")
