"""Until when a review can be decided, and what becomes of one nobody decided (rc93, the operator's rule of 25
December).

It closes half an hour before the slot it could still make, rings once an hour before that, and leaves quietly: one
line in What happened, and a week under Older reviews with one button that brings the same video back."""

import html
import json
import time
from datetime import UTC, datetime, timedelta, timezone

import pytest
from test_ui01e_review_panel import (
    a_review,
    approve_of,
    caption,
    card,
    deliver,
    items,
    make_bot,
    tap,
)
from test_ui01e_review_panel import clean_chat as clean_chat   # autouse there

from src import config, control, post_schedule, telegram_bot
from src.telegram_bot import TelegramApprovalBot

ABT = timezone(timedelta(hours=-6))


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ABT)


@pytest.fixture(autouse=True)
def slots(monkeypatch):
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])  # New York: 11:00 and 18:00 for the operator
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")


@pytest.mark.parametrize(
    "came, closes",
    [
        (at(25, 7, 40), at(25, 17, 30)),
        (at(25, 13, 59), at(25, 17, 30)),  # before 14:00: the day's last slot
        (at(25, 14, 1), at(26, 10, 30)),
        (at(25, 19), at(26, 10, 30)),  # later: tomorrow's first
    ],
)
def test_it_closes_half_an_hour_before_the_slot_it_could_still_make(came, closes):
    assert post_schedule.review_closes(came) == closes == came + timedelta(seconds=post_schedule.review_seconds(came))


@pytest.mark.parametrize(
    "times", [["12:00", "19:00"], ["18:00"], ["12:00", "13:00"], ["00:30", "02:00"], ["06:00", "23:30"]]
)
@pytest.mark.parametrize("zone", ["America/New_York", "Asia/Tokyo"])
def test_never_under_three_hours_whatever_the_slots_the_zone_and_the_clocks_change(monkeypatch, times, zone):
    monkeypatch.setattr(config, "REEL_POST_TIMES", times)
    monkeypatch.setattr(config, "POST_TIMEZONE", zone)
    for day in (
        datetime(2026, 12, 25, tzinfo=UTC),
        datetime(2027, 3, 13, 20, tzinfo=UTC),
        datetime(2027, 11, 6, 20, tzinfo=UTC),
    ):
        for quarter in range(0, 48 * 4):
            came = day + timedelta(minutes=15 * quarter)
            closes = post_schedule.review_closes(came)
            assert timedelta(hours=3) <= closes - came <= timedelta(hours=48)
            slot = closes + post_schedule.REVIEW_LEAD
            assert slot in post_schedule.day_slots(slot.astimezone(post_schedule.tz()).date())


def test_what_is_booked_or_set_in_the_settings_file_of_an_earlier_release_changes_nothing(monkeypatch):
    """Two Reels a day, a Reel at a time of its own, and a value still set for the old timeout."""
    import main

    monkeypatch.setenv("APPROVAL_TIMEOUT_SECONDS", "43200")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)  # no database: it asks for no booking
    assert abs(c._approval_window() - post_schedule.review_seconds(datetime.now(UTC))) <= 1
    assert not hasattr(config, "APPROVAL_TIMEOUT_SECONDS")


def _waiting(db, monkeypatch, closes_in, run_id="rv", bot=None):
    topic = db.list_all_topics()[0]["id"]
    if not db.get_run(run_id):
        db.create_run(run_id, topic)
        db.update_run(run_id, "pending_approval")
        db.record_approval(run_id, topic, 700)
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET expires_at=? WHERE run_id=?", (time.time() + closes_in, run_id))
    bot = bot or TelegramApprovalBot(db=db, bot_token="", chat_id="")
    rang = []
    monkeypatch.setattr(bot.review, "_kick", lambda: rang.append(1))
    monkeypatch.setattr("src.notice_conditions.sync", lambda *a, **k: {})
    return bot, rang


def test_it_rings_once_an_hour_before_whatever_restarts(db, monkeypatch):
    """Each wait ends when it has looked for the reminder, not after a time (0.3 s was too short on a busy machine)."""
    bot, rang = _waiting(db, monkeypatch, 3590)
    for _ in range(2):  # the wait, and the same wait taken up by the next process
        looked, remind = [], bot.review.remind

        def then_hand_off(*args, looked=looked, remind=remind, **kwargs):
            remind(*args, **kwargs)
            looked.append(1)

        class HandOff:   # reached once it has looked twice
            def __le__(self, _now, looked=looked):
                return len(looked) >= 2
        monkeypatch.setattr(bot.review, "remind", then_hand_off)
        bot.wait_for_decision("rv", timeout_seconds=9000, poll_interval=0.01, hand_off_at=HandOff())
        assert len(looked) == 2
        bot.wait_for_decision("rv", timeout_seconds=9000, poll_interval=0.01, hand_off_at=time.time() - 1)
        bot, more = _waiting(db, monkeypatch, 3590)
        rang += more
    assert len(rang) == 1


@pytest.mark.parametrize("closes_in, decision", [(3700, "pending"), (120, "pending"), (3590, "approved")])
def test_it_does_not_ring_earlier_nor_in_the_last_minutes_nor_when_it_is_decided(db, monkeypatch, closes_in, decision):
    bot, rang = _waiting(db, monkeypatch, closes_in)
    if decision != "pending":
        db.update_approval_decision("rv", decision, decided_by="test")
    bot.wait_for_decision("rv", timeout_seconds=9000, poll_interval=0.01, hand_off_at=time.time() + 0.2)
    assert rang == []


def _closed(db, tmp_path, monkeypatch, name="rv"):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, name)
    deliver(bot, db, root, payload, name, open_=False)
    monkeypatch.setattr(
        "src.notice_conditions.current",
        lambda db_: [c for c in __import__("src.notice_conditions", fromlist=["_reviews"])._reviews(db_)],
    )
    bot.layout.tick(force=True)
    assert items(db, "cond:reviews")
    assert db.mark_review_stale(name)
    bot.timeout_notice(name)
    bot.layout.tick(force=True)
    return bot, fake, root, payload


def _again(bot, db, root, payload, asked):
    """The command handler as the bot has it, its resend delivering at once (main.request_approval)."""
    real = control.make_command_handler(db, lambda: None, lambda *a, **k: "")

    def handler(command, args):
        if command != "resend":
            return real(command, args)
        asked.append(db.resolve_run(args))
        assert bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, asked[-1])
        return "📨 Sending it for review again…"

    return handler


def test_when_it_closes_it_leaves_quietly_and_stands_a_week_under_older_reviews(db, tmp_path, monkeypatch):
    from src import notifications as notes

    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    assert not notes.open_items(db) and not notes.pending_pushes(db)  # nothing needs you, nothing rings
    [line] = [i for i in notes.recent(db) if i["dedupe_key"] == "review-closed:rv"]
    assert "closed, not decided" in line["title"]
    handler = control.make_command_handler(db, lambda: None, lambda *a, **k: "")
    assert control.reviews_waiting_count(db) == 0 == len(control.reviews_waiting(db))
    text, rows = handler("creviews", "")
    assert "No reviews are waiting." in text
    assert ("🕘 Older reviews (1)", "v2.older:") in [(b["text"], b["callback_data"]) for row in rows for b in row]
    text, rows = handler("v2.older", "")
    offered = [b for row in rows for b in row if b["callback_data"].startswith("v2.again:")]
    assert len(offered) == 1 and offered[0]["text"].startswith("🎬 Open again") and len(offered[0]["text"]) <= 28
    topic = db.get_run("rv")["topic_id"]
    assert topic in db.topic_holds()  # its topic is not made anew meanwhile
    with db._conn() as conn:
        conn.execute(
            "UPDATE settings SET value=? WHERE key='review-stale:rv'",
            ((datetime.now(UTC) - timedelta(days=7, minutes=1)).isoformat(),),
        )
    assert not db.timed_out_reviews() and topic not in db.topic_holds()  # a week later it is free


def test_open_again_brings_the_same_video_back_for_a_decision_in_one_tap(db, tmp_path, monkeypatch):
    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    asked, video = [], (root / "master.mp4").read_bytes()
    tap(bot, f"v2.again:{db.run_key('rv')}", 1, handler=_again(bot, db, root, payload, asked))
    board = bot.review.board()
    assert asked == ["rv"] and approve_of(fake, board) and fake.files[fake.messages[board]["video"]] == video
    assert float(db.get_approval("rv")["expires_at"]) > time.time() + 3 * 3600 - 5
    assert not db.review_stale("rv") and bot.review.waiting() == ["rv"]
    # again: only opens it
    tap(bot, f"v2.again:{db.run_key('rv')}", board, handler=_again(bot, db, root, payload, asked))
    assert asked == ["rv"] and approve_of(fake, bot.review.board())


def test_open_again_says_so_when_its_checks_cannot_run(db, tmp_path, monkeypatch):
    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    tap(bot, f"v2.again:{db.run_key('rv')}", 1, handler=lambda c, a: "That run's folder is gone.")
    shown = html.unescape(card(bot) + caption(fake, bot.review.board()))
    assert "That run's folder is gone." in shown and not approve_of(fake, bot.review.board())
    assert db.review_stale("rv")


def test_a_review_open_when_it_closes_says_so_and_decides_nothing(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    old = approve_of(fake, board)
    db.mark_review_stale("rv")
    bot.dismiss_approval_buttons("rv")
    board = bot.review.board()
    assert "This review is closed" in caption(fake, board) and not approve_of(fake, board)
    tap(bot, old, board)
    assert db.get_approval("rv")["decision"] == "pending"


def test_the_failure_card_of_an_earlier_release_goes_at_the_first_round(db, tmp_path, monkeypatch):
    from src import notice_conditions
    from src import notifications as notes

    real = notice_conditions.current
    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    for key in ("fail:rv", "cond:timed-out"):  # as rc92 left them
        notes.post(db, notes.NEEDS, key, "Review timed out", "Its time is over.", run="rv")
    monkeypatch.setattr(notice_conditions, "current", real)
    notice_conditions.sync(db)
    assert not [i for i in notes.open_items(db) if i["dedupe_key"] in ("fail:rv", "cond:timed-out")]


def test_the_second_episode_of_a_day_is_not_held_by_a_closed_review(db, tmp_path, monkeypatch):
    """cadence.plan_second counts the reviews that still need one of today's slots."""
    _closed(db, tmp_path, monkeypatch)
    assert db.list_pending_approvals() == []
    assert json.loads(json.dumps(db.timed_out_reviews(), default=str))[0]["run_id"] == "rv"
    assert telegram_bot.REMIND_AT_LEAST < 3600
