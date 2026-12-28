"""rc100: the second review of the daily Facebook posts. The desk, the stand-in models and the clock are
tests/test_rc100_daily_text.py's; nothing reaches a network."""
import threading
from datetime import UTC, timedelta

import pytest
import test_rc100_daily_text as day

from src import config, fb_text_post as ft, fb_text_week as week

desk, models, clock, planned = day.desk, day.models, day.clock, day.planned
SUNDAY, MONDAY, _at, _said, _by_day = day.SUNDAY, day.MONDAY, day._at, day._said, day._by_day
FRIDAY = MONDAY + timedelta(days=4)


def _two(monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f1"])
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)

# ------------------------------------------------------------------ B1: a draft a restart left without its text
def _interrupted(db, kind="fb_text", when=MONDAY):
    """The row a process that stopped in the middle of the writing leaves behind."""
    return db.add_scheduled_post(f"run_{db.topics[0]}", kind, _at(when).astimezone(UTC).isoformat(), [], status="draft")


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
def test_a_draft_left_without_text_by_a_restart_does_not_fill_its_day(desk, models, clock, monkeypatch, kind):
    _two(monkeypatch)
    left = _interrupted(desk, kind)
    ft.plan_drafts(desk, SUNDAY)
    assert set(_by_day(desk)) == {MONDAY, FRIDAY} and ft.get(desk, left, kind) is None


def test_the_swap_job_waits_for_a_planning_pass_and_clears_the_same_rows(planned):
    post = _by_day(planned)[MONDAY]
    planned.tap("v2.weekswap", str(post["id"]))
    left = _interrupted(planned, when=MONDAY + timedelta(days=9))
    with ft._planning:                      # a planning pass is writing: that row may be the draft it writes now
        done = []
        job = threading.Thread(target=lambda: done.append(week.do_swaps(planned, planned.say, SUNDAY)))
        job.start()
        job.join(20)
        assert done == [[]] and ft.get(planned, left) and week._swapping(planned) == [post["id"]]
    assert len(week.do_swaps(planned, planned.say, SUNDAY)) == 1 and ft.get(planned, left) is None
