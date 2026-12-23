"""rc89 fix round 2 (review R2, R4, R5): a Wikimedia hold never fails a production run nor sets a topic aside.

The free engine researches a topic's facts on Wikipedia first. Under a hold (up to 24 h) that raised commons.RateLimited
through ScriptEngine._sheet to run_cycle's last except: the run failed, its topic was set aside as a content failure and
no other topic was tried. Now topics that need no research go first, one stopped by the hold stays queued and the run
moves on, and when none can be made one notice says until when. Real dispatch: run_cycle, resume_run and the real
sheet lookup; only the script and everything after it is a stand-in. No network."""
import importlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.test_rc_llmfail_2026_12_07 import _coordinator

import main
from src import asset_pipeline, commons, config, fact_sheet, free_llm, notifications, topic_engine
from src.local_time import until_words

A, B = "01_topic", "02_topic"


@pytest.fixture
def held(db, tmp_path, monkeypatch):
    """Two queued topics with their photos ready, A first; only B's facts are saved. `hold(hours)` starts a hold."""
    ap = importlib.reload(asset_pipeline)   # no hold yet; its store and reader on this test's database
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr("src.script_engine._ready", lambda: True)
    monkeypatch.setattr(ap, "first_ready", lambda ranked, skipped=None: next(iter(ranked), None))
    monkeypatch.setattr(topic_engine, "demote_thin", lambda ranked: (ranked, []))
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'published' WHERE id NOT IN (?, ?)", (A, B))
        conn.execute("UPDATE topics SET status = 'queued' WHERE id IN (?, ?)", (A, B))
    monkeypatch.setattr(db, "ranked_topics", lambda *a, **k: [t for t in (
        db.get_topic_by_id(A), db.get_topic_by_id(B)) if t["status"] == "queued"])

    class Held:
        saved, asked, made = {B}, [], []
        until = None

        def hold(self, hours=24):
            self.until = datetime.now(UTC) + timedelta(hours=hours)
            ap._store_hold(self.until)

        def items(self):
            return {i["dedupe_key"]: notifications.plain(i["title"] + " " + i["body"])
                    for i in notifications.open_items(db)}
    h = Held()
    h.saved, h.asked, h.made, h.ap = {B}, [], [], ap

    def load(topic_id, *a, **k):
        return {"topic_id": topic_id, "facts": [{"id": f"F{i}"} for i in range(9)]} if topic_id in h.saved else None

    def build(topic, deep=False):   # the research: Wikipedia is asked, and answers 429 when `limited`
        h.asked.append(topic["id"])
        if h.limited:
            h.hold()
            raise commons.RateLimited("en.wikipedia.org asked us to slow down (HTTP 429)")
        return load(B)
    h.limited = True
    monkeypatch.setattr(fact_sheet, "load", load)
    monkeypatch.setattr(fact_sheet, "build", build)
    monkeypatch.setattr(fact_sheet.topic_subject, "trimmed", lambda sheet, topic, n: sheet)
    monkeypatch.setattr(fact_sheet, "_rechecked_cards", lambda *a: None)

    def produce(topic, run_id, *a, **k):
        assert h.coord.script_engine._sheet(topic)
        h.made.append(topic["id"])
        return {"status": "simulated", "run_id": run_id, "topic_id": topic["id"]}
    h.coord = _coordinator(db, tmp_path, monkeypatch, produce)
    return h


def _status(db, tid):
    return db.get_topic_by_id(tid)["status"]


def test_a_24_hour_hold_makes_the_topic_that_needs_no_research_and_leaves_the_first_queued(held, db):
    held.hold(24)
    result = held.coord.run_cycle(None, dry_run=True)
    assert result["topic_id"] == B and held.made == [B] and held.asked == []
    assert _status(db, A) == "queued" and not [r for r in db.list_recent_runs(limit=9) if r["topic_id"] == A]
    assert held.items() == {}                          # nothing waits: the photo searches' own item is the panel's


def test_a_429_met_by_the_research_keeps_the_topic_and_moves_on(held, db):
    result = held.coord.run_cycle(None, dry_run=True)
    assert held.asked == [A] and held.made == [B] and result["topic_id"] == B
    assert _status(db, A) == "queued" and held.items() == {}
    run = next(r for r in db.list_recent_runs(limit=9) if r["topic_id"] == A)
    assert run["status"] == "failed" and run["error"].startswith("Waits: its facts must be researched")


@pytest.mark.parametrize("running", [True, False])   # the hold runs already, or the first topic's research meets it
def test_with_nothing_producible_one_notice_says_until_when_and_every_topic_stays(held, db, running):
    held.saved.clear()
    if running:
        held.hold(24)
    result = held.coord.run_cycle(None, dry_run=True)
    assert result["status"] == "waiting_research" and held.made == []
    assert _status(db, A) == _status(db, B) == "queued" and held.asked == ([] if running else [A])
    ((key, said),) = held.items().items()
    assert key == main.RESEARCH_WAIT
    assert f"This run waits for Wikimedia It waits until {until_words(held.until)}." in said
    assert "not tried again by itself today" in said and "set aside" not in said
    assert result["status"] in main.RUN_COMPLETED_STATUSES
    held.saved.add(B)                                  # the next run that starts answers it
    held.coord.run_cycle(None, dry_run=True)
    assert held.items() == {} and held.made == [B]


def test_a_hold_that_ends_while_the_run_is_made_changes_nothing_for_it_and_the_next_researches(held, db):
    held.hold(24)
    produce = held.coord._produce_and_publish

    def ends(topic, *a, **k):
        held.ap._held_until = None
        db.set_setting(held.ap.RATE_LIMIT_SETTING, "")
        from src.db import PipelineDatabase
        PipelineDatabase().set_setting(held.ap.RATE_LIMIT_SETTING, "")
        return produce(topic, *a, **k)
    held.coord._produce_and_publish = ends
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == B
    held.limited = False
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == A and held.asked == [A]


@pytest.mark.parametrize("words, extra", [("This topic waits", {"named": True}),
                                          ("The new version waits", {"_regenerations": 1})])
@pytest.mark.parametrize("running", [True, False])
def test_a_topic_someone_named_waits_in_its_own_words_and_no_other_is_made(held, db, words, extra, running):
    if running:
        held.hold(24)
    result = held.coord.run_cycle(A, dry_run=True, **extra)
    assert result["status"] == "waiting_research" and held.made == [] and _status(db, A) == "queued"
    ((_, said),) = held.items().items()
    assert said.startswith(words) and f"until {until_words(held.until)}" in said


def test_a_resumed_run_waits_too(held, db, tmp_path):
    db.create_run("run_old", A)
    db.update_run("run_old", "failed")
    (tmp_path / "run_old").mkdir()
    held.hold(24)
    assert held.coord.resume_run("run_old", dry_run=True)["status"] == "waiting_research"
    assert _status(db, A) == "queued" and list(held.items()) == [main.RESEARCH_WAIT]


def test_after_a_fact_starved_topic_the_next_is_one_that_needs_no_research(held, db, monkeypatch):
    held.hold(24)
    calls = []
    produce = held.coord._produce_and_publish

    def first_starves(topic, run_id, *a, **k):
        calls.append(topic["id"])
        if len(calls) == 1:
            raise fact_sheet.FactStarvedTopicError("too few")
        return produce(topic, run_id, *a, **k)
    held.coord._produce_and_publish = first_starves
    monkeypatch.setattr(held.coord.topic_engine, "get_next_topic", lambda: db.get_topic_by_id(A))
    result = held.coord.run_cycle(None, dry_run=True)
    assert calls == [B] and result["status"] == "waiting_research" and _status(db, A) == "queued"


def test_a_documentary_waits_beside_its_reel_and_alone_moves_on(held, db, monkeypatch):
    monkeypatch.setattr(config, "effective_format", lambda f: f)
    monkeypatch.setattr(config, "documentary_enabled", lambda: True)
    held.hold(24)
    until = held.until.isoformat()
    monkeypatch.setattr(held.coord, "produce_deep_dive", lambda topic, **k: {
        "status": "waiting_research", "run_id": "d", "topic_id": topic["id"], "until": until, "reason": "x"})
    result = held.coord.run_cycle(None, dry_run=True, content_format="dual")
    assert result["status"] == "simulated" and held.made == [B]
    ((_, said),) = held.items().items()
    assert said.startswith("The documentary waits for Wikimedia")


def test_the_documentarys_own_run_ends_as_a_wait_and_leaves_the_topic_as_it_is(held, db, monkeypatch):
    """produce_deep_dive itself: its deep sheet's research held, its run says why, no failure item."""
    monkeypatch.setattr(config, "documentary_enabled", lambda: True)
    coord = held.coord
    monkeypatch.setattr(coord, "_screen_photos", lambda topic: None)
    monkeypatch.setattr(coord.visual_engine, "get_scene_sequence", lambda topic: ["a.jpg"] * 40)
    monkeypatch.setattr(coord.visual_engine, "hero_image", lambda *a, **k: "a.jpg")
    monkeypatch.setattr("src.documentary_length.pictures_reach_floor", lambda *a: True)
    held.hold(24)
    made = coord.produce_deep_dive(db.get_topic_by_id(A), dry_run=True, run_id="run_long")
    assert made["status"] == "waiting_research" and made["until"] == held.ap.rate_limit_hold().isoformat()
    assert db.get_run("run_long")["error"].startswith("Waits: ") and _status(db, A) == "queued"
    assert held.items() == {} and held.asked == []


def test_the_deep_sheet_raises_the_same_hold(held, db):
    held.hold(24)
    with pytest.raises(fact_sheet.ResearchHeld, match="until"):
        held.coord.script_engine.deep_sheet(db.get_topic_by_id(A))
    assert held.asked == []


def test_another_engine_s_research_is_not_held(held, db, monkeypatch):
    monkeypatch.setattr(free_llm, "enabled", lambda: False)
    held.hold(24)
    held.limited = False
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == A


def test_a_batch_stops_with_one_item_that_says_until_when(held, db):
    held.saved.clear()
    held.hold(24)
    db.set_setting("produce_remaining", "2")
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    result = held.coord.run_cycle(None, dry_run=True)
    main.batch_step(db, result["status"], held.coord.telegram_bot.notify, launched=True)
    ((key, said),) = held.items().items()
    assert key == main.RESEARCH_WAIT and "Batch production stopped" in said and until_words(held.until) in said
    assert db.get_setting("produce_remaining") == "0"


@pytest.mark.parametrize("running", [True, False])
def test_the_nightly_prebuild_is_one_log_line_and_no_item(held, db, monkeypatch, caplog, running):
    held.saved.clear()
    monkeypatch.setattr(main, "prebuild_candidates", lambda db_, n: [db.get_topic_by_id(A), db.get_topic_by_id(B)])
    if running:
        held.hold(24)
    with caplog.at_level("INFO"):
        main.prebuild_sheets(db, held.coord.telegram_bot)
    assert held.items() == {} and held.asked == ([] if running else [A])
    assert caplog.text.count("Fact sheet pre-build") == 1


# --- R5: the museums are asked during a Wikimedia hold ---------------------------------------------------------------

def test_a_beat_s_museums_are_asked_while_commons_is_held(tmp_path, monkeypatch):
    from src import beat_images, museum_sources
    asked = []

    def refuse(*a, **k):
        raise commons.RateLimited("held")
    monkeypatch.setattr(commons, "search_widened", refuse)
    monkeypatch.setattr(commons, "search", refuse)
    monkeypatch.setattr(museum_sources, "cached_search", lambda query, *a, **k: asked.append(query) or [])
    item = SimpleNamespace(beat=1, query="a bronze gear", keywords=["gear"], broad="gear", outside_topic=True)
    beat_images._download([item], {"id": "t", "title": "T"}, tmp_path / "w", set(), "b")
    assert asked == ["a bronze gear"]


# --- R4: a Short's send is never tapped again on the restart notice's word --------------------------------------------

@pytest.mark.parametrize("taps, owed, words, count", [
    (["shnot"], 1, None, 0), (["ytshort", "rerender"], 1, "Re-render", 1),
    (["shnot"], 0, "use 🔎 Check YouTube Short first", 1), (["rerender"], 0, "tap again if it did not happen", 1)])
def test_the_restart_notice_never_says_to_tap_a_short_again(held, db, monkeypatch, taps, owed, words, count):
    from src import posting_view, telegram_state
    for n in range(owed):
        posting_view.short_owed(db, "run_x", str(n), True)
    monkeypatch.setattr(telegram_state, "interrupted", lambda *a: list(taps))
    held.coord.telegram_bot._say_interrupted_taps()
    said = held.items().get("taps-interrupted")
    if words is None:
        assert said is None
        return
    assert words in said and f"{count} tap(s)" in said
    assert "Post the YouTube Short" not in said
    assert ("tap again" in said) == ("rerender" in taps)


def test_the_words_of_the_wait_are_json_safe_for_the_launcher(held):
    held.saved.clear()
    held.hold(24)
    result = held.coord.run_cycle(None, dry_run=True)
    assert json.loads(json.dumps(result))["until"] == held.ap.rate_limit_hold().isoformat()
