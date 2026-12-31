"""Busy picture requests are shared across the bot, background worker and photo-fetch subprocess."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
from tests.test_rc92_busy import BUSY, Answer
from tests.test_rc98_day_worker import world as worker_world

from src import asset_pipeline as ap
from src import commons, control, day_worker

world = worker_world
API = "https://commons.wikimedia.org/w/api.php"
DOWNLOAD = "https://upload.wikimedia.org/wikipedia/commons/c/c1/File.jpg"
SEARCH = {"generator": "search", "gsrsearch": "old harbour"}


@pytest.fixture
def isolated(db, monkeypatch):
    from src import db as database

    w = SimpleNamespace(db=db, asked=[], answer=Answer(BUSY), at=datetime(2026, 12, 30, tzinfo=UTC), seconds=0)

    def get(url, **kw):
        w.asked.append((url, kw.get("params")))
        return w.answer

    def move(seconds):
        w.at += timedelta(seconds=seconds)
        w.seconds += seconds

    w.move = move
    monkeypatch.setattr(database, "DB_PATH", db.db_path)
    monkeypatch.setattr(ap, "_hold_database", lambda: db)
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons, "_search_rests_until", {})
    monkeypatch.setattr(commons, "time", SimpleNamespace(monotonic=lambda: w.seconds, sleep=lambda seconds: None))
    monkeypatch.setattr(commons.requests, "get", get)
    return w


def _busy():
    with pytest.raises(requests.RequestException, match="too busy"):
        commons._get(API, SEARCH)


def test_a_five_hour_stream_of_refusals_goes_ten_thirty_then_two_hours(isolated, monkeypatch):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    for step, wait in enumerate([600, 1800, 7200, 7200], 1):
        _busy()
        assert len(w.asked) == step
        commons._search_rests_until.clear()   # a different process
        assert commons.search_rest_seconds() == wait
        assert ap.search_rests()
        w.move(wait - 1)
        _busy()
        assert len(w.asked) == step
        w.move(1)
        assert commons.search_rest_seconds() == 0
    w.move(86400)
    _busy()
    assert commons.search_rest_seconds() == 600
    assert len(w.asked) == 5


@pytest.mark.parametrize("url, params", [
    (API, SEARCH), (API, {"generator": "categorymembers"}), (API, {"prop": "imageinfo"}),
    ("https://commons.m.wikimedia.org/wiki/File:A.jpg", None), (DOWNLOAD, None),
])
def test_a_busy_search_stops_every_type_of_picture_read_after_restart(isolated, url, params):
    w = isolated
    _busy()
    assert len(w.asked) == 1
    commons._search_rests_until.clear()
    w.answer = Answer({"query": {}})
    with pytest.raises(requests.RequestException, match="too busy"):
        commons.get(url, params=params)
    assert len(w.asked) == 1
    assert commons._get("https://en.wikipedia.org/w/api.php", {"titles": "Harbour"}).ok
    assert commons.get("https://museum.example/picture.jpg").ok
    assert len(w.asked) == 3


def test_a_ready_category_cannot_launch_a_second_photo_fetch(isolated, monkeypatch, tmp_path):
    _busy()
    commons._search_rests_until.clear()
    monkeypatch.setattr(ap, "_run_fetch", lambda *a, **kw: pytest.fail("no subprocess during a busy period"))
    assert not ap._fetch("01_topic", tmp_path)


@pytest.mark.parametrize("url", [API, DOWNLOAD, "https://en.wikipedia.org/w/api.php"])
def test_one_wikimedia_429_ends_the_call_even_for_a_short_retry_after(isolated, url):
    w = isolated
    w.answer = Answer({})
    w.answer.status_code, w.answer.ok, w.answer.headers = 429, False, {"Retry-After": "1"}
    with pytest.raises(commons.RateLimited):
        commons._get(url, stream=url == DOWNLOAD)
    assert len(w.asked) == 1
    w.answer = Answer({"query": {}})
    with pytest.raises(commons.RateLimited):
        commons._get(API, SEARCH)
    assert len(w.asked) == 1
    assert ap.rate_limit_hold()


def test_late_replies_do_not_spend_the_next_backoff_window(isolated, monkeypatch):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for delay in (600, 1800, 7200):
            assert list(pool.map(lambda _: commons_pause.refused(), range(6))) == [delay] * 6
            w.move(delay)
    assert commons_pause.remaining() == 0


def test_the_picture_switch_survives_a_restart_but_does_not_erase_the_server_hold(isolated, monkeypatch):
    from src import autopilot, commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    handler = control.make_command_handler(w.db, lambda: None, lambda: "")
    initial = w.db.get_setting(autopilot.LIVE)
    _busy()
    result = handler("v2.selfpics", "pause")
    assert isinstance(result, tuple)
    _, rows = result
    assert commons_pause.paused(w.db) and commons_pause.paused()
    assert any(b["callback_data"] == "v2.selfpics:resume" for row in rows for b in row)
    commons._search_rests_until.clear()
    with pytest.raises(requests.RequestException, match="paused"):
        commons._get(API)
    result = handler("v2.selfpics", "resume")
    assert isinstance(result, tuple)
    _, rows = result
    assert any(b["callback_data"] == "v2.selfpics:pause" for row in rows for b in row)
    assert not commons_pause.paused()
    _busy()
    assert len(w.asked) == 1
    assert w.db.get_setting(autopilot.LIVE) == initial


def test_manual_pause_during_pacing_stops_the_call_before_the_network(isolated, monkeypatch):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons.time, "sleep", lambda seconds: commons_pause.switch(w.db, True))
    with pytest.raises(requests.RequestException, match="paused"):
        commons._get(DOWNLOAD, stream=True)
    assert not w.asked


def test_background_limits_charge_every_refusal_today_and_recover_tomorrow(world):
    w = world
    start = w.now
    w.busy = lambda: w.now < start + timedelta(hours=24)
    w.play(1)
    assert len(w.asked) == 3
    day = day_worker.today(w.db, start + timedelta(hours=23))
    assert day["searches"] == day["refusals"] == 3
    assert sum(day["searched"].values()) == 3
    assert day["over"]
    w.play(2)
    assert any(at >= start + timedelta(days=1) for at, _ in w.asked)
