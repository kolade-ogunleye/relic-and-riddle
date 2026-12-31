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


@pytest.mark.parametrize("outcome", ["full", "short", "unrated", "error", "manual", "429", "busy", "none", "empty"])
def test_telegram_reviews_saved_fallbacks_after_an_incomplete_search(isolated, monkeypatch, tmp_path, outcome):
    from scripts import fetch_commons_images as child
    from src import commons_pause, control, image_review, telegram_images, topic_intake
    from src.operator_jobs import NotNow

    w, tid = isolated, "01_topic"
    topic = {"id": tid, "title": "Port & Harbour"}
    saved = {"full": 20, "none": 0, "empty": 0}.get(outcome, 3)
    checked = []
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    held = []
    monkeypatch.setattr(ap, "rate_limit_hold", lambda: held[0] if held else None)
    monkeypatch.setattr(commons, "search_rest_seconds", lambda: 0)
    monkeypatch.setattr(w.db, "get_topic_by_id", lambda *a: topic)
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {tid: {"queries": ["Harbour"]}})
    monkeypatch.setattr(telegram_images, "topic_for", lambda *a: topic)
    monkeypatch.setattr(child, "reconfirm_held", lambda *a: {"confirmed": 1, "held": 0})

    def fetch(*a, **kw):
        if outcome != "empty":
            commons_pause.interrupted()
        if outcome == "manual":
            commons_pause.switch(w.db, True)
        elif outcome == "429":
            held.append(w.at + timedelta(hours=1))
        elif outcome == "busy":
            monkeypatch.setattr(commons, "search_rest_seconds", lambda: 360)
        return saved

    def screen(subject, folder):
        checked.append((subject, folder))
        if outcome == "error":
            raise OSError("test screening unavailable")
        return 0 if outcome == "unrated" else saved

    def pictures(*a):
        have = (saved - 1) if checked and outcome in ("full", "short") else 0
        return SimpleNamespace(have=have, need=9, kind=topic_intake.SHORT)

    monkeypatch.setattr(child, "fetch_topic", fetch)
    monkeypatch.setattr(image_review, "screen_unchecked", screen)
    monkeypatch.setattr(topic_intake, "pictures", pictures)
    monkeypatch.setattr(topic_intake, "search_from", lambda *a: None)
    handle = control.make_command_handler(w.db, lambda: None, lambda: "", assets_dir=tmp_path)
    ref = telegram_images.topic_ref(tid)
    if outcome in ("none", "manual", "429", "busy"):
        with pytest.raises(NotNow, match={"none": "interrupted", "manual": "paused",
                                          "429": "429", "busy": "busy"}[outcome]):
            handle("fetchimages", ref)
        assert len(checked) == int(outcome == "busy")
    else:
        text, buttons = handle("fetchimages", ref)
        assert checked == [(topic, tmp_path / tid)]
        assert "Port &amp; Harbour" in text and "licence" in text.lower()
        assert buttons[0][0]["callback_data"] == "v2.pics:" + ref
        if outcome == "empty":
            assert "0 eligible" in text
        else:
            assert "incomplete" in text.lower()
            assert f"{saved} saved" in text and f"{pictures().have} usable" in text
            assert "9 needed" in text and "eligible" not in text and "fetch again" not in text.lower()
    assert commons_pause.SKIPPED.get() is None


@pytest.mark.parametrize("failure", [requests.Timeout, requests.ConnectionError, commons.RateLimited])
@pytest.mark.parametrize("saved, missing", [(3, False), (9, False), (20, False), (20, True)])
def test_fetch_screens_the_saved_museum_set_when_a_short_search_raises(
        isolated, monkeypatch, tmp_path, failure, saved, missing):
    from scripts import fetch_commons_images as child
    from tests.test_image_ranking import _met_fetch

    from src import commons_pause, image_review, telegram_images

    tid = "t"
    topic = {"id": tid, "title": "Zhang Heng"}
    seen = []

    def run(spec):
        spec["queries"] = ["Zhang Heng"]
        monkeypatch.setattr(child, "reconfirm_held", lambda *a: {"confirmed": 1, "held": 0})
        monkeypatch.setattr(ap, "rate_limit_hold", lambda: None)
        monkeypatch.setattr(commons, "search_rest_seconds", lambda: 0)
        monkeypatch.setattr(telegram_images, "topic_for", lambda *a: topic)
        monkeypatch.setattr(telegram_images, "_image_queries", lambda: {tid: spec})
        monkeypatch.setattr(isolated.db, "get_topic_by_id", lambda *a: topic)
        monkeypatch.setattr(image_review, "screen_unchecked", lambda t, folder: seen.append(
            len(ap.load_credits(folder)["images"])))
        handle = control.make_command_handler(isolated.db, lambda: None, lambda: "", assets_dir=tmp_path)
        ref = telegram_images.topic_ref(tid)
        text, buttons = handle("fetchimages", ref)
        assert seen == [saved]
        assert "Search incomplete" in text and f"{saved} saved" in text and "0 usable" in text
        assert "licence" in text.lower() and "Fetch again" not in text
        assert buttons[0][0]["callback_data"] == "v2.pics:" + ref

    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=0, sa_photos=0, target=20, met=saved,
                               essential="Unique object of Zhang Heng" if missing else None,
                               fail=(1, failure("offline test")), run=run)
    assert len(titles) == saved and sum(who == "commons" for who, _ in asked) == 1
    assert commons_pause.SKIPPED.get() is None


@pytest.mark.parametrize("event", ["retired", "pause", "limited", "usable", "paused_busy"])
def test_an_interrupted_fetch_counts_only_current_rows_and_obeys_late_holds(
        isolated, monkeypatch, tmp_path, event):
    from scripts import fetch_commons_images as child
    from src import commons_pause, image_review, telegram_images
    from src.operator_jobs import NotNow

    db, topic = isolated.db, {"id": "t", "title": "Port"}
    screened, held = [], []
    monkeypatch.setattr(telegram_images, "topic_for", lambda *a: topic)
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {"t": {"queries": ["Port"]}})
    monkeypatch.setattr(child, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda: held[0] if held else None)
    monkeypatch.setattr(commons, "search_rest_seconds", lambda: 0)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *a: screened.append(True))

    def fetch(*a, **kw):
        commons_pause.interrupted()
        if event == "paused_busy":
            commons_pause.switch(db, True)
            monkeypatch.setattr(commons, "search_rest_seconds", lambda: 600)
        raise requests.Timeout("offline test")

    def read(folder):
        if event == "pause":
            commons_pause.switch(db, True)
        if event == "limited":
            held.append(datetime.now(UTC) + timedelta(minutes=10))
        images = [{"license": "CC BY-SA 4.0"}]
        if event != "retired":
            images += [{"license": "CC0"}]
        return {"images": images}

    monkeypatch.setattr(child, "fetch_topic", fetch)
    monkeypatch.setattr(telegram_images, "load_credits", read)
    if event == "usable":
        found = telegram_images.fetch_images(db, tmp_path, "t")
        assert isinstance(found, telegram_images.PartialFetch) and found.count == 1
        assert screened == [True]
    else:
        with pytest.raises(NotNow, match={"retired": "interrupted", "pause": "paused", "paused_busy": "paused",
                                          "limited": "429"}[event]):
            telegram_images.fetch_images(db, tmp_path, "t")
        assert not screened
    assert commons_pause.SKIPPED.get() is None


def _busy():
    with pytest.raises(requests.RequestException, match="too busy"):
        commons._get(API, SEARCH)


@pytest.mark.parametrize("other", [None, {"code": "bad-query"}, "malformed"])
def test_an_array_of_errors_still_records_and_honours_a_busy_answer(isolated, monkeypatch, other):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    w.answer = Answer({"error": other, "errors": [None, {"code": "bad-query"}, BUSY["error"]]})
    _busy()
    assert len(w.asked) == 1 and commons.search_rest_seconds() == 600
    _busy()
    assert len(w.asked) == 1


@pytest.mark.parametrize("reason", ["general", "category", "subject", "clean"])
def test_a_timeout_during_a_fallback_already_has_the_interruption_marker(
        isolated, monkeypatch, capsys, tmp_path, reason):
    from scripts import fetch_commons_images as child
    from tests.test_rc97_asked import SPEC, TOWER
    from src import commons_pause, museum_sources, photo_queries, storyboard

    class Stopped(BaseException):
        pass

    asked = []
    monkeypatch.setattr(commons, "_ANCHORS", {})
    monkeypatch.setattr(photo_queries, "query_plan", lambda spec: (spec["queries"], spec["keywords"], {}))
    monkeypatch.setattr(photo_queries, "require_identity", lambda *a: None)
    monkeypatch.setattr(photo_queries, "with_categories", lambda spec, topic: spec)
    monkeypatch.setattr(storyboard, "generate_storyboard", lambda *a: None)
    monkeypatch.setattr(child, "search_graded", lambda *a, **kw: [])

    def answer(url, **kw):
        params = kw.get("params") or {}
        query = params.get("gsrsearch", "")
        if reason == "category" and params.get("generator") == "categorymembers":
            asked.append("category")
            raise requests.Timeout("listing")
        if query:
            which = "subject" if "tones" in query else "general"
            asked.append(which)
            if which == reason:
                raise requests.Timeout("query")
        return Answer({"query": {"pages": {}, "categorymembers": [], "search": []}})

    def stopped(*args, **kwargs):
        raise Stopped

    monkeypatch.setattr(commons.requests, "get", answer)
    monkeypatch.setattr(museum_sources, "search_all", stopped)
    spec = {**SPEC, "museums": True, "commons_categories": ["Nemi Tower"]}
    with pytest.raises(Stopped):
        child.fetch_topic(TOWER, spec, assets_dir=tmp_path)
    assert "general" in asked and (reason == "clean" or reason in asked)
    assert capsys.readouterr().out.count(commons_pause.PAUSE_LINE) == int(reason != "clean")
    assert commons_pause.SKIPPED.get() is None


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


@pytest.mark.parametrize("manual", [True, False])
def test_thumbnails_share_both_picture_holds_after_a_restart(isolated, manual):
    from src import commons_pause

    w = isolated
    if manual:
        commons_pause.switch(w.db, True)
    else:
        commons_pause.refused()
    w.answer = Answer({"query": {}})
    with pytest.raises(requests.RequestException, match="paused|busy"):
        commons._get("https://thumb.wikimedia.org/wikipedia/commons/thumb/2/26/Wide.jpg/900px-Wide.jpg", stream=True)
    assert not w.asked


@pytest.mark.parametrize("answer", [{"query": {}}, {"error": {"code": "other"}}])
def test_only_a_good_answer_resets_the_busy_sequence(isolated, monkeypatch, answer):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    _busy()
    w.move(601)
    w.answer = Answer(answer)
    assert commons._get(API, SEARCH).ok
    w.answer = Answer(BUSY)
    _busy()
    assert commons.search_rest_seconds() == (600 if "query" in answer else 1800)


def test_a_success_arriving_late_cannot_clear_a_new_pause(isolated, monkeypatch):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    _busy()
    w.move(601)

    def answer(*args, **kw):
        assert commons_pause.refused() == 1800
        return Answer({"query": {}})

    monkeypatch.setattr(commons.requests, "get", answer)
    assert commons._get(API, SEARCH).ok
    assert commons.search_rest_seconds() == 1800


@pytest.mark.parametrize("direction", ["read", "write"])
def test_a_standalone_client_shares_a_rate_limit_without_a_daemon(isolated, monkeypatch, direction):
    w = isolated
    monkeypatch.setattr(commons, "_hold_reader", None)
    monkeypatch.setattr(commons, "_hold_store", None)
    monkeypatch.setattr(ap, "_held_until", None)
    if direction == "write":
        w.answer = Answer({})
        w.answer.status_code, w.answer.headers = 429, {"Retry-After": "60"}
        with pytest.raises(commons.RateLimited):
            commons._get(API, SEARCH)
        assert ap._stored_hold()
        assert len(w.asked) == 1
    else:
        ap._store_hold(datetime.now(UTC) + timedelta(hours=1))
        w.answer = Answer({"query": {}})
        with pytest.raises(commons.RateLimited):
            commons._get(API, SEARCH)
        assert not w.asked


def test_a_stale_reader_cannot_shorten_or_refresh_another_clients_hold(isolated, monkeypatch):
    w = isolated
    start = datetime.now(UTC)
    end = start + timedelta(hours=3)
    w.db.set_setting(ap.RATE_LIMIT_SETTING, end.isoformat())

    def stored():
        with w.db._conn() as conn:
            return tuple(conn.execute("SELECT value,updated_at FROM settings WHERE key=?",
                                      (ap.RATE_LIMIT_SETTING,)).fetchone())

    before = stored()
    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "_stored_hold", lambda: None)  # another process has an out-of-date reading
    ap._store_hold(start + timedelta(minutes=10))
    assert stored() == before and ap._held_until == end


def test_a_manual_pause_during_child_startup_is_not_an_empty_search(isolated, monkeypatch, tmp_path, capsys):
    import sys
    from scripts import fetch_commons_images as child
    from src import commons_pause, topic_store

    db = isolated.db
    monkeypatch.setattr(child, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(topic_store, "read_queries", lambda *a: {"01_topic": {"queries": ["Bridge"]}})
    monkeypatch.setattr(child, "fetch_topic", lambda *a, **k: pytest.fail("searched while paused"))

    def fetch(cmd, limit):
        monkeypatch.setattr(sys, "argv", cmd[1:])
        commons_pause.switch(db, True)
        code = child.main()
        commons_pause.switch(db, False)
        return SimpleNamespace(returncode=code, stdout=capsys.readouterr().out, stderr="")

    monkeypatch.setattr(ap, "_run_fetch", fetch)
    assert ap._fetch("01_topic", tmp_path)
    assert ap.search_interrupted() and not isolated.asked


@pytest.mark.parametrize("fault", ["manual", "429", "timeout", "api"])
def test_a_standalone_beat_can_widen_after_a_refused_category_without_waiting_an_hour(
        isolated, monkeypatch, fault):
    from src import commons_pause

    w = isolated
    monkeypatch.setattr(commons, "_ANCHORS", {})
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "_search_rests_until", None)
    topic = {"id": "harbour", "title": "Harbour"}
    query = "Harbour arch near quay"

    def answer(url, **kw):
        params = kw.get("params") or {}
        w.asked.append(params)
        if params.get("generator") == "search":
            if not w.seconds and fault == "manual":
                commons_pause.switch(w.db, True)
            return Answer({"query": {"pages": {}}})
        if not w.seconds:
            if fault == "timeout":
                raise requests.Timeout("test timeout")
            if fault == "429":
                resp = Answer({})
                resp.status_code, resp.ok, resp.headers = 429, False, {"Retry-After": "601"}
                return resp
            return Answer({"error": {"code": "query-failed"}})
        if params.get("srnamespace") == 14:
            return Answer({"query": {"search": [{"title": "Category:Harbour"}]}})
        return Answer({"query": {"pages": {"17": {"title": "Category:Harbour", "categoryinfo": {"files": 20}}}}})

    monkeypatch.setattr(commons.requests, "get", answer)
    _, tried = commons.search_widened(query, lambda: commons.topic_anchor(topic))
    assert tried == [(query, 0)]
    assert commons_pause.SKIPPED.get() is None
    w.move(610)
    commons_pause.switch(w.db, False)
    w.db.set_setting(ap.RATE_LIMIT_SETTING, "")
    ap._held_until = None
    _, tried = commons.search_widened(query, lambda: commons.topic_anchor(topic))
    assert len(tried) >= 2 and all("category:" in phrase for phrase, _ in tried[1:])
    assert commons_pause.SKIPPED.get() is None


@pytest.mark.parametrize("entry", ["cli", "telegram", "direct"])
@pytest.mark.parametrize("mode", ["manual", "429", "busy", "late", "empty", "counts_timeout", "counts_lag",
                                  "counts_503", "counts_error", "counts_errors", "title_error", "title_errors",
                                  "query_error", "query_errors", "query_timeout", "query_lag", "query_503",
                                  "listing_error", "listing_errors", "listing_timeout"])
def test_an_interrupted_category_lookup_never_counts_as_a_complete_search(
        isolated, monkeypatch, tmp_path, capsys, mode, entry):
    import sys

    from scripts import fetch_commons_images as child
    from src import commons_pause, image_review, museum_sources, photo_queries, storyboard
    from src import telegram_images as tg
    from src import topic_intake, topic_store
    from src.operator_jobs import NotNow

    w, tid = isolated, "01_topic"
    topic = w.db.get_topic_by_id(tid)
    spec = {"queries": ["Harbour"], "keywords": ["Harbour"]}
    if mode.startswith("listing_"):
        spec["commons_categories"] = ["Harbour"]
    monkeypatch.setattr(commons, "_ANCHORS", {})
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "_search_rests_until", None)
    monkeypatch.setattr(child, "PipelineDatabase", lambda: w.db)
    monkeypatch.setattr(child, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *a: None)
    monkeypatch.setattr(storyboard, "generate_storyboard", lambda *a: None)
    monkeypatch.setattr(topic_store, "read_queries", lambda *a: {tid: spec})
    monkeypatch.setattr(tg, "_image_queries", lambda: {tid: spec})
    monkeypatch.setattr(photo_queries, "with_categories", lambda spec, topic: spec)
    monkeypatch.setattr(photo_queries, "query_plan", lambda spec: (spec["queries"], spec["keywords"], {}))
    monkeypatch.setattr(photo_queries, "require_identity", lambda *a: None)
    monkeypatch.setattr(photo_queries, "curated_queries", lambda spec: spec["queries"])
    monkeypatch.setattr(photo_queries, "naming_keywords", lambda spec: spec["keywords"])
    if mode == "429":
        w.answer = Answer({})
        w.answer.status_code, w.answer.ok, w.answer.headers = 429, False, {"Retry-After": "601"}
    elif mode == "empty":
        w.answer = Answer({"query": {"search": []}})
    elif mode.startswith(("counts_", "title_", "query_", "listing_")):
        topic = {"id": tid, "title": "Harbour"}
        monkeypatch.setattr(w.db, "get_topic_by_id", lambda *a: topic)
        monkeypatch.setattr(tg, "topic_for", lambda *a: topic)

        def answer(url, **kw):
            params = kw.get("params") or {}
            w.asked.append((url, params))
            if mode.startswith("listing_") and params.get("generator") != "categorymembers":
                return Answer({"query": {"search": [], "pages": {}}})
            if mode.startswith("counts_") and params.get("srnamespace") == 14:
                return Answer({"query": {"search": [{"title": "Category:Harbour"}]}})
            if mode.endswith("_timeout"):
                raise requests.Timeout("test timeout")
            if mode.endswith("_lag"):
                raise commons.ServerLag("test server lag")
            if mode.endswith("_503"):
                raise requests.HTTPError("test unavailable")
            if mode.endswith("_errors"):
                return Answer({"errors": [{"code": "query-failed"}]})
            return Answer({"error": {"code": "query-failed"}})

        monkeypatch.setattr(commons.requests, "get", answer)

    def ordinary(*a, **kw):
        if mode == "manual":
            commons_pause.switch(w.db, True)
        return []

    def museum(*a, **kw):
        if mode == "late":
            w.move(610)
        return []

    monkeypatch.setattr(child, "search_graded", lambda *a, **kw: [])
    monkeypatch.setattr(child, "search", commons.search if mode.startswith("query_") else ordinary)
    monkeypatch.setattr(museum_sources, "search_all", museum)
    if entry == "telegram":
        if mode == "empty":
            assert tg.fetch_images(w.db, tmp_path, tg.topic_ref(tid))[:2] == (tid, 0)
        else:
            with pytest.raises(NotNow, match="busy|paused|interrupted|429"):
                tg.fetch_images(w.db, tmp_path, tg.topic_ref(tid))
    elif entry == "direct" and mode.startswith("query_"):
        with pytest.raises(requests.RequestException):
            child.fetch_topic(topic, spec, assets_dir=tmp_path)
    elif entry == "direct":
        assert child.fetch_topic(topic, spec, assets_dir=tmp_path) == 0
    else:
        monkeypatch.setattr(sys, "argv", ["fetch", "--topic-id", tid, "--out-dir", str(tmp_path)])
        child.main()
        assert capsys.readouterr().out.count(commons_pause.PAUSE_LINE) == int(mode != "empty")
    assert commons_pause.SKIPPED.get() is None
    credits = ap._load_pool(tmp_path / tid)
    assert (topic_intake.SEARCH_COMPLETE in credits) == (mode == "empty")
    seen = SimpleNamespace(kind=topic_intake.SHORT)
    retry = topic_intake.search_from(seen, credits)
    assert retry and (retry > datetime.now(UTC) + timedelta(days=29)) == (mode == "empty")
    if mode == "empty":
        assert w.asked
    elif mode.startswith("listing_"):
        assert any(params.get("generator") == "categorymembers" for _, params in w.asked)
        assert topic_intake.SEARCH_COMPLETE not in credits
        return
    else:
        assert (tid, "") not in commons._ANCHORS
        if mode.startswith("counts_"):
            assert any(params.get("prop") == "categoryinfo" for _, params in w.asked)
        else:
            assert len(w.asked) == int(mode != "manual")
    if mode.startswith("query_"):
        assert all(params.get("generator") == "search" for _, params in w.asked)
    elif not mode.startswith("counts_"):
        assert all(params.get("srnamespace") == 14 for _, params in w.asked)
    if mode == "late":
        assert w.seconds >= 610 and not commons.search_rest_seconds()


@pytest.mark.parametrize("mode", ["busy", "429", "manual", "paused_elsewhere"])
@pytest.mark.parametrize("ending", ["empty", "added", "timed_out"])
def test_refusal_is_remembered_even_if_the_museum_pass_outlasts_it(
        isolated, monkeypatch, tmp_path, capsys, mode, ending):
    import subprocess
    import sys
    from contextvars import Context

    from scripts import fetch_commons_images as child
    from src import commons_pause, config, image_review, topic_store

    w = isolated
    tid = "01_topic"
    folder = tmp_path / tid
    folder.mkdir()
    ap.save_credits(folder, {"images": []})
    attempts = []
    if mode == "429":
        w.answer = Answer({})
        w.answer.status_code, w.answer.ok, w.answer.headers = 429, False, {"Retry-After": "1"}
    monkeypatch.setattr(config, "PHOTO_POOL_FETCH_PASSES", 3)
    monkeypatch.setattr(commons_pause, "_now", lambda: w.at)
    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "_search_rests_until", None)
    monkeypatch.setattr(child, "PipelineDatabase", lambda: w.db)
    monkeypatch.setattr(child, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(topic_store, "read_queries", lambda *a: {tid: {"queries": ["Bridge"]}})
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **kw: {"status": "short", "kept": 0})
    monkeypatch.setattr(ap, "pool_ready", lambda *a, **kw: False)
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a: "short")

    def get_photos(*a, **kw):
        if mode == "manual":
            commons_pause.switch(w.db, True)
        elif mode == "paused_elsewhere":
            commons_pause.refused()
        with pytest.raises(requests.RequestException):
            commons._get(API, SEARCH)
        if ending == "added":
            from PIL import Image
            Image.new("RGB", (72, 96), "navy").save(folder / "museum.jpg")
            ap.save_credits(folder, {"images": [{"file": "museum.jpg"}]})
        if ending != "timed_out":
            # The operator resumed or the hold expired during the museum fallback.
            w.move(7500)
            commons_pause.switch(w.db, False)
            w.db.set_setting(ap.RATE_LIMIT_SETTING, "")
            ap._held_until = None
        return 0

    def run_child(cmd, limit):
        attempts.append(cmd)
        monkeypatch.setattr(sys, "argv", cmd[1:])
        code = Context().run(child.main)
        output = capsys.readouterr().out
        if ending == "timed_out":
            raise subprocess.TimeoutExpired(cmd, limit, output=output.encode())
        return SimpleNamespace(returncode=code, stdout=output, stderr="")

    monkeypatch.setattr(child, "fetch_topic", get_photos)
    monkeypatch.setattr(ap, "_run_fetch", run_child)
    ap._ensure_pool({"id": tid}, tmp_path, refresh=True)
    assert len(attempts) == 1
    assert len(w.asked) == int(mode in ("busy", "429"))
    saved = ap._load_pool(folder)
    assert not ap.searched_empty_recently(saved)
    if ending == "added":
        assert saved["pool_fetch_added"] == 1
    else:
        assert ap.TRIED_AT in saved and "pool_fetched_at" not in saved
    if ending != "timed_out":
        assert not ap.search_rests() and not ap.rate_limit_hold() and not commons_pause.paused()


@pytest.mark.parametrize("mode", ["operator", "429"])
def test_timeout_without_output_still_respects_a_current_picture_pause(isolated, monkeypatch, tmp_path, mode):
    from src import commons_pause, image_review

    def expire(cmd, limit):
        if mode == "operator":
            commons_pause.switch(isolated.db, True)
        else:
            ap._store_hold(datetime.now(UTC) + timedelta(minutes=20))
        raise ap.subprocess.TimeoutExpired(cmd, limit)

    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "_run_fetch", expire)
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **kw: {"status": "short", "kept": 0})
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a: "short")
    folder = tmp_path / "01_topic"
    folder.mkdir()
    ap.save_credits(folder, {"images": []})
    ap._ensure_pool({"id": "01_topic"}, tmp_path, refresh=True)
    saved = ap._load_pool(folder)
    assert ap.TRIED_AT in saved and not ap.searched_empty_recently(saved)


def test_a_child_timeout_keeps_the_interrupt_that_windows_delivers_only_on_close(tmp_path, monkeypatch):
    from src import commons_pause

    class Process:
        stopped = False

        def communicate(self, timeout=None):
            if not self.stopped:
                raise ap.subprocess.TimeoutExpired(["fixture"], timeout)
            return commons_pause.PAUSE_LINE + "\n", ""

        def poll(self):
            return 1 if self.stopped else None

        def kill(self):
            self.stopped = True

    proc = Process()
    monkeypatch.setattr(ap.subprocess, "Popen", lambda *a, **k: proc)
    with ap.stop_when(lambda: False), pytest.raises(ap.subprocess.TimeoutExpired) as caught:
        ap._run_fetch(["fixture"], 0)
    assert proc.stopped
    assert caught.value.output == commons_pause.PAUSE_LINE + "\n"


@pytest.mark.parametrize("mode", ["busy", "429", "elsewhere", "paid"])
def test_only_a_workers_own_refusals_are_counted_even_if_it_stops_early(world, monkeypatch, mode):
    from src import commons_pause
    w = world
    w.now += timedelta(hours=11)
    monkeypatch.setattr(ap, "_hold_database", lambda: w.db)
    monkeypatch.setattr(ap, "_held_until", None)
    if mode == "paid":
        w.rest = w.now + timedelta(minutes=20)
        monkeypatch.setattr(day_worker, "_look", lambda *a: pytest.fail("no paid work during a busy period"))
        assert day_worker.step(w.db, w.sheet, w.now) == ""
        return

    def fetch(*args, **kwargs):
        if mode == "elsewhere":
            w.rest = w.now + timedelta(minutes=20)
            return False
        if mode == "busy":
            commons_pause.refused()
            commons_pause.refused()  # two late replies on the same attempt
        else:
            ap._store_hold(datetime.now(UTC) + timedelta(minutes=20))
        raise InterruptedError("child exited before its summary")

    monkeypatch.setattr(ap, "ensure_pool", fetch)
    assert day_worker._search(w.db, w.now)
    day = day_worker.today(w.db, w.now)
    assert day["searches"] == 1
    assert day.get("refusals", 0) == int(mode == "busy")
    assert bool(day.get("over")) == (mode == "429")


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
