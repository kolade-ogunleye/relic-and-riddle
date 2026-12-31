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


@pytest.fixture(autouse=True)
def midday(monkeypatch):
    """The time of this test, not of the import (a run of the suite takes longer than an hour), in a zone where it is
    early afternoon: what the tests put minutes and hours before it is on the day they mean, whenever they run."""
    monkeypatch.setitem(globals(), "NOW", datetime.now(UTC))
    monkeypatch.setattr(config, "TIMEZONE", f"Etc/GMT{NOW.hour - 13:+d}")


@pytest.fixture
def day(db, tmp_path, monkeypatch):
    """The daemon with the real panel behind its messages; the daily run was due ten minutes ago."""
    monkeypatch.setattr("src.today.due_time", lambda db_, now: day.due)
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
    day = type("Day", (), {"until": NOW + timedelta(hours=3), "due": NOW - timedelta(minutes=10)})()
    day.start, day.db = start, db
    return day


def _rang(db, key):
    """The item of this key when it asks to ring, its ring then counted as heard."""
    items = [i for i in notes.pending_pushes(db) if i["dedupe_key"] == key]
    notes.clear_pushes(db, [i["id"] for i in items])
    return items[0] if items else None


def _run(db, run_id, status, made=None):
    made = made or NOW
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
    daemon = day.start(lambda captured: day.db.set_setting(control.PAUSED_KEY, "true") or {"status": "paused"})
    daemon.run(content_format="dual")
    assert not notes.has_key(day.db, "no-video")


# ------------------------------------------------------------------ B5: another run was still going
def _blocked(day, made=None, status="scheduled"):
    """The daily run comes while another one runs; that one then ends. The daemon, its new jobs."""
    def during(captured):
        if not day.daemon.blocked:
            day.daemon.blocked = True
            day.daemon.run(content_format="dual")            # 07:00, the lock is held
            assert "Today's video waits" in today.line(day.db)
            assert not notes.pending_pushes(day.db)           # quiet: it still comes
            if made:
                _run(day.db, "other", status, made=made)
        return {"status": "simulated", "run_id": "other"}
    daemon = day.start(during)
    daemon.blocked = False
    daemon.run(manual=True)
    return daemon


def test_the_daily_run_starts_when_the_other_one_ends(day):
    daemon = _blocked(day)
    assert daemon.started() == [{"content_format": "dual", "waited": True, "wait_due": day.due}]
    control.queue_manual_run(day.db, {"content_format": "reel"})
    daemon.run(**daemon.started()[0])
    assert today.waiting(day.db) is None                      # it had its turn
    assert daemon.started()[1:] == [{"manual": True, "content_format": "reel", "extra": None, "resume": None,
                                     "queued": True}]         # then the manual one
    daemon.jobs.clear()
    daemon.run(content_format="dual", waited=True)            # a second start of the same wait does nothing
    assert daemon.started() == []


@pytest.mark.parametrize("event", ["expired", "changed", "cleared", "made", "at_limit"])
@pytest.mark.parametrize("when", ["scheduler", "preparation"])
def test_daily_wait_is_still_current_at_the_last_start_decision(day, monkeypatch, event, when):
    daemon = _blocked(day)
    request = daemon.started()[0]
    daemon.jobs.clear()
    real_worker = main.run_in_worker
    launched = []
    later = day.due + timedelta(days=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(main, "datetime", Clock)

    def change():
        if event == "expired":
            day.until = NOW - timedelta(milliseconds=30)
        elif event == "changed":
            today.wait(day.db, later)
        elif event == "cleared":
            today.wait(day.db, None)
        elif event == "made":
            _run(day.db, "already", "scheduled")
        else:
            day.until = NOW

    def prepare(*a, **kw):
        if when == "preparation":
            change()
        dispatch = kw["dispatch"]

        def guarded(spawn):
            def start():
                launched.append(True)
                return spawn()
            return dispatch(start)

        return real_worker(*a, **{**kw, "dispatch": guarded})

    monkeypatch.setattr(main, "run_in_worker", prepare)
    if when == "scheduler":
        change()
    daemon.run(**request)
    assert launched == [True] * (event == "at_limit")
    assert bool(day.db.get_setting(today.STARTED_KEY)) == (event == "at_limit")
    assert today.waiting(day.db) == (later if event == "changed" else None)
    assert notes.has_key(day.db, "no-video") == (event == "expired")
    if event == "expired":
        assert "too late" in _rang(day.db, "no-video")["body"]
    if event == "changed":
        assert notes.has_open(day.db, "daily-skipped")


def test_the_other_run_made_the_days_video(day):
    daemon = _blocked(day, made=NOW - timedelta(minutes=10))
    assert daemon.started() == [] and today.waiting(day.db) is None and not notes.has_key(day.db, "no-video")


def test_a_new_version_of_an_older_video_is_not_the_days_video(day):
    assert _blocked(day, made=NOW - timedelta(days=1, minutes=10)).started()


def test_too_late_for_its_slot_rings(day):
    day.until = NOW - timedelta(minutes=1)
    daemon = _blocked(day)
    assert daemon.started() == [] and "too late" in _rang(day.db, "no-video")["body"]
    assert today.waiting(day.db) is None and not notes.has_open(day.db, "daily-skipped")
    assert "too late" in today.refused_since(day.db, NOW.timestamp() - 60)


def test_a_wait_outlives_a_restart(day):
    today.wait(day.db, NOW - timedelta(minutes=10))
    daemon = day.start(None)
    daemon.jobs.clear()
    daemon.run(manual=True)                                   # any run's end, the start, or the 10-minute reconcile
    assert daemon.started()[0]["waited"] is True


def test_a_wait_found_a_day_later_speaks_of_its_own_day(day):
    due = NOW - timedelta(days=1)
    day.until = due + timedelta(hours=3)
    daemon = day.start(None)
    today.wait(day.db, due)
    daemon.run(manual=True)
    item = _rang(day.db, "no-video")
    assert daemon.started() == [] and today.waiting(day.db) is None
    assert item["title"] == "No video yesterday" and "its turn came too late" in item["body"]
    assert today.refused_since(day.db, NOW.timestamp() - 60) == ""   # not why today has none
    assert today.missed_start(day.db, NOW.timestamp() - 1200, NOW.timestamp())   # nor does it hide today's lost start


def test_a_refusal_of_yesterday_is_not_told_again_after_midnight(day, monkeypatch):
    """Refused at its time, listed that day as "Daily run"; the bot was then off until the next morning."""
    import json
    from src.operator_jobs import record_not_started
    due = NOW - timedelta(hours=30)
    monkeypatch.setattr("src.today.due_time", lambda db_, now: due)
    key = "operator_job:" + record_not_started(day.db, "Daily run", "skipped: production is paused.")

    def lost(listed):
        job = {**json.loads(day.db.get_setting(key)), "updated_at": listed.isoformat()}
        day.db.set_setting(key, json.dumps(job))
        return today.missed_start(day.db, due.timestamp() + 3600, NOW.timestamp())
    assert lost(due + timedelta(seconds=5)) is None
    assert lost(NOW) == due                                   # today's own refusal says nothing of that day


def test_yesterdays_wait_does_not_hide_todays_lost_start(day):
    today.wait(day.db, NOW - timedelta(days=1))
    assert today.missed_start(day.db, NOW.timestamp() - 1200, NOW.timestamp())
    today.wait(day.db, NOW - timedelta(minutes=10))
    assert today.missed_start(day.db, NOW.timestamp() - 1200, NOW.timestamp()) is None   # this day's still comes


def test_a_day_is_the_operators_day_whatever_zone_a_time_is_written_in(monkeypatch):
    """Failed in CI from 00:00 to 00:10 UTC: yesterday's 00:05 and 23:55 are one day in UTC, two in this zone."""
    monkeypatch.setattr(config, "TIMEZONE", "Etc/GMT-13")
    due = datetime(2026, 12, 26, 23, 55, tzinfo=UTC)
    assert not today.same_day(due - timedelta(hours=23, minutes=50), due)
    assert today.same_day(due + timedelta(hours=1), due)


def test_two_days_without_a_video_stand_in_one_message(day):
    db, now = day.db, NOW.timestamp()
    daemon = day.start(None)
    assert daemon
    main.say_no_video(db, main.PipelineCoordinator().telegram_bot, "The first reason.", NOW - timedelta(days=1))
    main.say_no_video(db, main.PipelineCoordinator().telegram_bot, "The second reason.")
    item = _rang(db, "no-video")
    assert item["title"] == "No video today" and "The second reason." in item["body"]
    assert "No video yesterday: The first reason." in item["body"]
    assert today.no_video(db, now, "Again.", now)[0].endswith("Again.")   # heard: said once


def test_the_next_daily_run_does_not_swallow_a_wait_of_the_day_before(day):
    day.until = NOW - timedelta(hours=20)
    daemon = day.start(lambda captured: None)
    today.wait(day.db, NOW - timedelta(days=1))
    daemon.run(content_format="dual")
    assert _rang(day.db, "no-video")["title"] == "No video yesterday" and today.waiting(day.db) is None


def test_a_run_that_waited_and_was_lost_before_its_record_rings(day):
    """Second review, 1: due 07:00, started at 10:00 when the other run ended, the power went at 10:02."""
    due, start = NOW - timedelta(hours=3), NOW.timestamp()
    seen = []

    def during(captured):
        seen.append(today.missed_start(day.db, start + 120, start + 1200))
    daemon = day.start(during)
    today.wait(day.db, due)
    _run(day.db, "other", "failed", made=due + timedelta(minutes=5))   # the one it waited for is no run of its own
    day.due = due
    daemon.run(content_format="dual", waited=True)
    assert seen == [due]
    record = today.missed_start(day.db, start + 9000, start + 9100)    # hours later that is long settled
    assert record is None


def test_a_pause_when_its_turn_comes_keeps_the_wait(day, monkeypatch):
    daemon = _blocked(day)
    job = daemon.started()[0]
    daemon.jobs.clear()
    day.db.set_setting(control.PAUSED_KEY, "true")
    daemon.run(**job)
    assert today.waiting(day.db) and notes.has_open(day.db, "daily-skipped")
    daemon.run(manual=True)                                   # one you asked for ends, still paused
    assert daemon.started() == [] and today.waiting(day.db)
    day.db.set_setting(control.PAUSED_KEY, "false")
    daemon.run(manual=True)
    assert daemon.started() == [job]                          # there is still time
    daemon.jobs.clear()
    day.until = NOW - timedelta(minutes=1)
    daemon.run(manual=True)
    assert daemon.started() == [] and _rang(day.db, "no-video")   # there is not
    assert not notes.has_open(day.db, "daily-skipped")


def test_the_waits_line_goes_also_when_its_run_fails(day):
    ended = []

    def during(captured):
        ended.append(1)
        if len(ended) == 1:
            day.daemon.run(content_format="dual")
            return {"status": "simulated", "run_id": "other"}
        return {"status": "failed", "error": "OSError: no space left"}
    daemon = day.start(during)
    daemon.run(manual=True)
    assert notes.has_open(day.db, "daily-skipped")
    daemon.run(**daemon.started()[0])
    assert _rang(day.db, "no-video") and not notes.has_open(day.db, "daily-skipped")


def test_how_late_it_may_start(db, monkeypatch):
    """The slot it was for less a run of full length; the other times of the timetable, never into the next day."""
    monkeypatch.setattr(config, "POST_TIMEZONE", "UTC")
    monkeypatch.setattr(config, "run_deadline_limits", lambda *a: (3 * 3600.0, 4 * 3600.0))
    due = datetime(2026, 12, 28, 7, 0, tzinfo=UTC)
    for times, hour in ((["19:00"], 16), (["12:00"], 9), (["09:00"], 21), (["05:00"], 21)):
        monkeypatch.setattr(config, "REEL_POST_TIMES", times)
        assert today.start_until(db, due) == due.replace(hour=hour)


# ------------------------------------------------------------------ M1: a batch
@pytest.fixture
def batch(db):
    def notify(text, **k):
        emoji, title, subject, body = notes.parse(text)
        notes.post(db, notes.NEEDS if k.get("group") == "needs" else notes.INFO, k["key"], title, body, emoji=emoji,
                   replace=k.get("replace", False), matter=k.get("matter"))

    def start(n):
        assert "Producing" in main.reserve_batch(db, n, lambda: "", lambda: None)

    def step(status="failed", error="RuntimeError: no pictures", run_id=None):
        # Each completed episode after the first was taken from the batch queue.
        if entry := control.startable_manual_run(db):
            assert entry.get("batch") and control.remove_manual_run(db, entry)
        return main.batch_step(db, status, notify, run_id=run_id, launched=True, error=error)
    return type("Batch", (), {"start": staticmethod(start), "step": staticmethod(step), "db": db})


def test_a_batch_that_stops_rings_once_per_stop_and_never_says_it_goes_on(batch):
    for _ in range(2):                                        # a second batch that stops the same way rings too
        batch.start(5)
        assert not notes.has_open(batch.db, "batch-failed")   # the new batch answers the last one's message
        assert batch.step() and "goes on" in _rang(batch.db, "batch-failed")["body"]
        assert batch.step() and _rang(batch.db, "batch-failed") is None   # the same failure again: one matter
        assert not batch.step()
        item = _rang(batch.db, "batch-failed")
        assert item["title"] == "Batch stopped" and "goes on" not in item["body"] and item["count"] == 1
        assert not item.get("members")


def test_a_stop_that_rang_by_itself_leaves_no_goes_on_behind(batch):
    batch.start(5)
    assert batch.step() and _rang(batch.db, "batch-failed")
    assert not batch.step("crashed", None)                    # the crash has its own message, which rings
    assert not notes.has_open(batch.db, "batch-failed") and notes.has_open(batch.db, "batch-stopped")


def test_an_expired_batch_no_longer_goes_on(batch):
    batch.start(5)
    assert batch.step()
    batch.db.set_setting(main.BATCH_STARTED_KEY, (NOW - timedelta(days=2)).isoformat())
    assert control.end_expired_batch(batch.db) and not notes.has_open(batch.db, "batch-failed")


def test_the_last_episode_of_a_batch_that_did_not_begin_rings(batch):
    batch.start(1)
    assert not batch.step(error="OSError: no space left")
    item = _rang(batch.db, "batch-failed")
    assert item["title"] == "Batch ended" and "no space left" in item["body"]


def test_with_two_reels_a_day_one_booked_slot_leaves_the_other_for_a_daily_run_that_waits(db, monkeypatch):
    """The day counted as taken, so the waiting run could start until 21:00, too late for its 19:00 ET slot."""
    from zoneinfo import ZoneInfo

    from src import cadence, post_schedule
    monkeypatch.setattr(cadence, "two", lambda source: True)
    due = datetime(2026, 12, 25, 7, 0, tzinfo=ZoneInfo("America/Edmonton"))   # 09:00 ET; the slots are 12:00 and 19:00
    first, last = post_schedule.day_slots(due.astimezone(post_schedule.tz()).date())
    monkeypatch.setattr(db, "list_scheduled_posts", lambda *a, **k: [
        {"kind": "reel", "status": "pending", "due_at": first.astimezone(UTC).isoformat(), "run_id": "b"}])
    length = timedelta(seconds=config.run_deadline_limits()[0])
    assert today.start_until(db, due) == last - length > due
