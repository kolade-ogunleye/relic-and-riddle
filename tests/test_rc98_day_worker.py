"""The day worker (rc98, src/day_worker.py): one step every ten minutes for the waiting topics, on a clock that is moved
over a whole week, with a stand-in for Commons and for every model."""
import json
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from src import asset_pipeline as ap
from src import autopilot, config, control, day_worker, topic_intake
from src.topic_intake import APPROVE, FACTS, IN, MISSED, SHORT, UNMEASURED, Intake

ABT = ZoneInfo("Etc/GMT+6")
MONDAY = datetime(2027, 1, 4, 0, 0, tzinfo=ABT)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from src.db import PipelineDatabase
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": f"t{i:02d}", "title": f"Topic {i:02d}", "hook": "h", "location": {}}
                                           for i in range(24)]}), encoding="utf-8")
    db = PipelineDatabase(tmp_path / "w.db", bank)
    conn = sqlite3.connect(str(db.db_path))   # one connection: a week is a thousand looks
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous = OFF")

    @contextmanager
    def shared():
        with conn:
            yield conn
    monkeypatch.setattr(db, "_conn", shared)
    db.set_setting(autopilot.LIVE, "1")
    w = SimpleNamespace(db=db, now=MONDAY, kinds={t["id"]: UNMEASURED for t in db.list_all_topics()},
                        busy=lambda: False, rest=None, hold=None, release=False, asked=[], looks=[], sheets=[],
                        stops=[], lists=set())
    for name, value in {"ANTHROPIC_API_KEY": "", "TIMEZONE": "Etc/GMT+6", "DAILY_RUN_TIME": "07:00",
                        "DAY_WORKER_SEARCHES": 24, "DAY_WORKER_SHEETS": 5, "DAY_WORKER_USD": 1.5,
                        "AUTOPILOT_DAY_USD": 8.0, "PAID_FALLBACK_HEAVY_MONTHLY_USD": 0,
                        "PAID_FALLBACK_LIGHT_MONTHLY_USD": 0, "MEDIA_MONTHLY_BUDGET_USD": 0}.items():
        monkeypatch.setattr(config, name, value)

    def seen(tid, *a):
        return Intake(w.kinds[tid], 9 if w.kinds[tid] in (IN, FACTS, APPROVE) else 3, 9)
    monkeypatch.setattr(topic_intake, "pictures", seen)
    monkeypatch.setattr(topic_intake, "state", lambda t, *a, **k: seen(t["id"]))
    monkeypatch.setattr(topic_intake, "_record", lambda tid, *a: {"images": [], "tid": tid})
    monkeypatch.setattr(topic_intake, "due_for_search", lambda topics, *a: [
        t for t in topics if w.kinds[t["id"]] in (UNMEASURED, MISSED)])
    monkeypatch.setattr(topic_intake, "to_look_at", lambda topics, *a: (
        [], [t for t in topics if w.kinds[t["id"]] == APPROVE]))
    monkeypatch.setattr(ap, "search_rests", lambda: w.rest if w.rest and w.rest > w.now else None)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda *a: w.hold if w.hold and w.hold > w.now else None)
    monkeypatch.setattr(ap, "listing_due", lambda t, *a: t["id"] in w.lists)
    monkeypatch.setattr(ap, "documentary_space_short", lambda *a: None)
    monkeypatch.setattr(control, "release_waits", lambda: w.release)

    from src import commons_pause

    def fetch(topic, *a, refresh=False, **k):
        w.asked.append((w.now, topic["id"]))
        stop = ap._stop.get()
        w.stops.append(stop)
        if w.busy() and topic["id"] not in w.lists:
            w.rest = w.now + timedelta(minutes=10)
            with db._conn() as current:
                commons_pause.attribute(current, rate_limited=False)
            return False
        w.kinds[topic["id"]] = APPROVE if int(topic["id"][1:]) % 3 else SHORT
        return False
    monkeypatch.setattr(ap, "ensure_pool", fetch)

    def review(topic, *a, **k):
        w.looks.append((w.now, topic["id"]))
        db.record_llm_usage("m", 1, 1, 0, 0.03, task="paid-fallback:light")
        w.kinds[topic["id"]] = FACTS
        return {"status": "approved"}
    monkeypatch.setattr("src.image_review.review_pool", review)

    def sheet(fits, but, begins):
        topic = next((t for t, k in w.kinds.items() if k == FACTS and t not in but), None)
        if topic is None:
            return 0
        assert fits(60)
        begins(topic)
        w.sheets.append((w.now, topic))
        w.kinds[topic] = IN
        return 1

    def play(days=7, at=None):
        at = dict(at or {})
        end = MONDAY + timedelta(days=days)
        while w.now < end:
            for hour in [h for h in at if MONDAY + timedelta(hours=h) <= w.now]:
                at.pop(hour)(w)
            day_worker.step(db, sheet, w.now)
            w.now += timedelta(minutes=10)
        return w
    w.sheet, w.play = sheet, play
    yield w
    conn.close()


def days(rows):
    return Counter((at - MONDAY).days for at, _ in rows)


def ready(w):
    return sum(k == IN for k in w.kinds.values())


def test_a_week_makes_topics_ready_until_there_are_enough(world):
    w = world.play()
    assert ready(w) == topic_intake.FILL_UNTIL   # and then it rests
    assert max(days(w.sheets).values()) <= 5 and max(days(w.asked).values()) <= 24
    assert len(set(t for _, t in w.asked)) == len(w.asked)   # no topic twice
    for at, _ in w.asked:   # none that could reach into the nightly pass or the daily run
        minutes = at.hour * 60 + at.minute   # a search may take 100, and 30 are kept free before 03:00 and 07:00
        assert minutes >= 420 or minutes <= 50 or 195 <= minutes <= 290, at


def test_a_busy_day_costs_its_share_and_categories_cannot_bypass_the_pause(world):
    world.busy = lambda: MONDAY <= world.now < MONDAY + timedelta(days=1)
    world.lists = {"t10", "t11"}
    w = world.play(3)
    monday = [t for at, t in w.asked if (at - MONDAY).days == 0]
    assert 0 < len(monday) <= 3 and not world.lists.intersection(monday)
    assert max(Counter(monday).values()) <= day_worker.TIMES
    gaps = [b - a for (a, x), (b, y) in zip(w.asked, w.asked[1:], strict=False)
            if (b - MONDAY).days == 0 and x not in w.lists and y not in w.lists]
    assert min(gaps) >= timedelta(minutes=10)   # the search is never asked while it rests
    assert ready(w) >= 5


def test_a_429_ends_the_day_s_searches(world):
    def told(w):
        w.hold = w.now + timedelta(minutes=30)
    real = ap.ensure_pool

    def fetch(topic, *a, **k):
        from src import commons_pause
        told(world)
        with world.db._conn() as current:
            commons_pause.attribute(current, rate_limited=True)
        return real(topic, *a, **k)
    ap.ensure_pool = fetch
    try:
        w = world.play(2)
    finally:
        ap.ensure_pool = real
    assert days(w.asked) == {0: 1, 1: 1}


def test_a_restart_gives_no_second_share_and_loses_nothing(world):
    world.play(1)
    kept = world.db.get_setting(day_worker.DAY)
    assert json.loads(kept)["searches"] == len(world.asked)
    # another process reads the same row: nothing is held in memory
    assert day_worker.today(world.db, world.now - timedelta(minutes=10)) == json.loads(kept)


@pytest.mark.parametrize("what, why", [
    ("pause", "paused"), ("off", "switched off"), ("release", "new version"), ("run", "video is being made"),
    ("night", "other work"), ("hold", "Wikimedia"), ("spent", "$1.50 for today"), ("day", "limit of $5"),
    ("claude", "no monthly limit")])
def test_what_goes_first(world, monkeypatch, what, why):
    db, now = world.db, MONDAY + timedelta(hours=9)
    world.now = now
    assert day_worker.held(db, now) == ""
    if what == "pause":
        db.set_setting(control.PAUSED_KEY, "true")
    elif what == "off":
        autopilot.switch(db, False)
    elif what == "release":
        world.release = True
    elif what == "run":
        db.create_run("run_x", "t00")
        db.set_active_progress("run_x", "Topic 00", 1, 5)
    elif what == "night":
        db.set_setting("busy:the nightly fact-sheet build", json.dumps({"started": now.isoformat()}))
    elif what == "hold":
        world.hold = now + timedelta(hours=1)
    elif what == "spent":
        day_worker._keep(db, now, usd=1.5)
    elif what == "day":
        db.record_media_usage("kling-3.0", "x", 7.9)
        with db._conn() as conn:
            conn.execute("UPDATE media_usage SET created_at = ?", (now.astimezone(ZoneInfo("UTC")).isoformat(),))
    elif what == "claude":
        monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-ant-made-up-key-for-this-test")
        monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 0)
    assert why in day_worker.held(db, now)
    assert day_worker.step(db, world.sheet, now) == "" and not world.asked


def test_a_search_ends_once_a_run_or_a_version_waits(world):
    world.now = MONDAY + timedelta(hours=9)
    day_worker.step(world.db, world.sheet, world.now)
    [stop] = world.stops
    assert not stop()
    world.release = True
    assert stop()
    world.release = False
    autopilot.switch(world.db, False)
    assert stop()
    autopilot.switch(world.db, True)
    world.db.set_setting(control.PAUSED_KEY, "true")
    assert stop()


def test_the_daemon_asks_for_one_waiting_topic_s_facts(db, monkeypatch):
    import main
    seen = []
    monkeypatch.setattr(topic_intake, "choose", lambda ranked: (ranked, {t["id"]: Intake(FACTS) for t in ranked}))
    monkeypatch.setattr(topic_intake, "state", lambda t, *a: Intake(FACTS))
    monkeypatch.setattr("src.visual_engine.VisualEngine.get_scene_sequence", lambda self, t: [])
    monkeypatch.setattr("src.fact_sheet.load", lambda tid: None)
    monkeypatch.setattr("src.fact_sheet.research_hold", lambda: None)
    monkeypatch.setattr("src.fact_sheet.rebuild_refused_recently", lambda tid: False)
    monkeypatch.setattr("src.fact_sheet.build", lambda t: seen.append(t["id"]))
    bot = SimpleNamespace(notify=lambda *a, **k: None)
    assert main.prebuild_sheets(db, bot, 1, upcoming=0, fits=lambda s: True) == 1 and len(seen) == 1
    assert main.prebuild_sheets(db, bot, 1, upcoming=0, fits=lambda s: False) == 0 and len(seen) == 1


def test_one_search_a_day_for_a_topic_without_the_picture_it_asks_about(world):
    world.kinds = {t: MISSED if t < "t04" else SHORT for t in world.kinds}
    world.now = MONDAY + timedelta(hours=9)
    for _ in range(5):
        day_worker.step(world.db, world.sheet, world.now)
        world.kinds = {t: MISSED if t < "t04" else SHORT for t in world.kinds}   # none was found
        world.now += timedelta(minutes=10)
    assert [t for _, t in world.asked] == ["t00"]


def test_one_bad_topic_never_takes_the_day_s_fact_sheets(world):
    world.kinds = {t: FACTS if t in ("t00", "t01", "t02") else IN if t < "t10" else SHORT for t in world.kinds}
    tried = []

    def fails(fits, but, begins):
        topic = next((t for t, k in world.kinds.items() if k == FACTS and t not in but), None)
        if topic:
            begins(topic)
            tried.append((topic, day_worker.today(world.db, world.now)["sheets"]))   # counted before it is built
        return int(bool(topic))
    world.now = MONDAY + timedelta(hours=9)
    for _ in range(6):
        day_worker.step(world.db, fails, world.now)
    assert tried == [("t00", 1), ("t01", 2), ("t02", 3)]
