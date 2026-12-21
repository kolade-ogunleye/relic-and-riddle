"""rc86, carousel part 2, fix round 2 (the second review's required fixes 1 to 6 and optional items 3, 4 and 6).

FACEBOOK_CAROUSEL_DAYS narrows the carousel days on which the carousel also goes to Facebook; unset, every output
and every call is as before the setting existed. The fixtures are the lane's own: the bench of
docs/reviews/rc86-carousel-2026-12-20/measure.py and the real upload path of tests/test_rc86_carousel_platforms.py
(the real slot loop, _post_photos, MetaPublisher and Upload-Post client; only the HTTP call is a stand-in)."""
from datetime import date, datetime, time, timedelta

import pytest
import test_qf68_run_cost as qf68
import test_rc86_carousel_order as order
import test_rc86_carousel_platforms as plat

from src import post_schedule

M = order.M
bench = order.bench
qf68_db = qf68.db                    # QF-68's own database fixture, for its slot-loop test run on every weekday
WEEK = plat.WEEK
MIDWEEK = plat.MIDWEEK
MONDAY = date(2026, 12, 21)


# ------------------------------------------------------------------ fix 1. unset, the poster is called as before

def _asked_by_weekday(bench, monkeypatch, carousel, facebook):
    """What the real slot loop passes to _post_photos beside (post, run, kind), by the weekday of the slot. A day
    outside CAROUSEL_DAYS has no slot of its own: there the loop is given a stand-in slot, the only way it gets
    to such a day (tests/test_qf68_run_cost.py does the same)."""
    plat._days(monkeypatch, carousel, facebook)
    real = post_schedule.carousel_time

    def every_day(day):
        return real(day) or datetime.combine(day, time(18), post_schedule.tz())
    monkeypatch.setattr(post_schedule, "carousel_time", every_day)
    asked = {}
    for n, name in enumerate(WEEK):
        slot = every_day(MONDAY + timedelta(days=n))
        episode = {"run": "ep", "title": "Episode", "made": "2026-12-10T20:00:00+00:00",
                   "reel": ("posted", slot - timedelta(hours=49))}
        db, ids = bench.build(name, [episode], slot)
        coord = bench.coordinator(db)
        calls = []

        def post_photos(post, run, kind, *more, _calls=calls, _db=db, **named):
            _calls.append((more, named))
            _db.update_scheduled_post(post["id"], "published")
            return "published"
        coord._post_photos = post_photos
        coord._post_carousel_if_due(slot)
        assert len(calls) == 1, (name, calls)                 # the loop did post in that slot
        asked[name] = calls[0]
    return asked


@pytest.mark.parametrize("carousel", [MIDWEEK, WEEK])
def test_unset_the_poster_gets_no_platforms_argument_on_any_weekday(bench, monkeypatch, carousel):
    """With the setting unset the slot loop calls the poster as it did before the setting existed: three
    arguments and no `platforms`, on 7 of 7 weekdays, with the default carousel days and with all seven."""
    asked = _asked_by_weekday(bench, monkeypatch, carousel, None)
    assert asked == {name: ((), {}) for name in WEEK}


@pytest.mark.parametrize("carousel, facebook, narrowed", [
    (WEEK, MIDWEEK, ["mon", "fri", "sat", "sun"]),            # production's days with the recommended value
    (MIDWEEK, ["tue"], ["wed", "thu"]),                       # Mon, Fri, Sat, Sun: no carousel day, no argument
    (WEEK, [], WEEK),
])
def test_only_a_carousel_day_outside_the_facebook_days_narrows_the_call(bench, monkeypatch, carousel, facebook,
                                                                        narrowed):
    asked = _asked_by_weekday(bench, monkeypatch, carousel, facebook)
    assert asked == {name: ((), {"platforms": ["instagram"]} if name in narrowed else {}) for name in WEEK}


@pytest.mark.parametrize("ahead", range(7))
def test_the_run_cost_slot_test_passes_on_every_weekday(qf68_db, tmp_path, monkeypatch, ahead):
    """tests/test_qf68_run_cost.py::test_carousel_draws_bind_run_id, unchanged, with its clock on today and on each
    of the six days after: it gives the loop a slot of its own at "now" and a poster that takes three arguments,
    so it failed on every day outside the default CAROUSEL_DAYS (4 of 7)."""
    real = qf68.datetime

    class Ahead(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + timedelta(days=ahead)
    monkeypatch.setattr(qf68, "datetime", Ahead)
    qf68.test_carousel_draws_bind_run_id(qf68_db, tmp_path, monkeypatch)
