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
from src import asset_pipeline, commons, config, control, fact_sheet, free_llm, notifications, topic_intake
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
    ready = topic_intake.Intake(topic_intake.IN, 9, 9)   # both in the queue: what is tested is the hold's own order
    monkeypatch.setattr(topic_intake, "pictures", lambda tid, assets_dir=None: ready)
    monkeypatch.setattr(topic_intake, "state", lambda topic, *a, **k: ready)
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
    assert run["status"] == control.WAITED and run["error"].startswith("Waits: its facts must be researched")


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
    assert f"Wikipedia asked us to wait until {until_words(held.until)}," in said
    assert "The next daily run after that makes it" in said and "set aside" not in said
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


@pytest.mark.parametrize("running", [True, False])
def test_a_topic_someone_named_waits_in_its_own_words_and_no_other_is_made(held, db, running):
    if running:
        held.hold(24)
    result = held.coord.run_cycle(A, dry_run=True, named=True)
    assert result["status"] == "waiting_research" and held.made == [] and _status(db, A) == "queued"
    ((_, said),) = held.items().items()
    assert said.startswith("This topic waits") and f"until {until_words(held.until)}" in said


def _item(db, key):
    return next(i for i in notifications.open_items(db) if i["dedupe_key"] == key)


def test_a_resumed_run_waits_with_its_re_render_and_is_left_as_it_was(held, db, tmp_path):
    db.create_run("run_old", A)
    db.update_run("run_old", "failed", error="RuntimeError: the voice stopped")
    notifications.note_outage(db, "run_old", "Gemini was unavailable")
    db.record_topic_status(A, "failed")
    (tmp_path / "run_old").mkdir()
    held.hold(24)
    assert held.coord.resume_run("run_old", dry_run=True)["status"] == "waiting_research"
    run = db.get_run("run_old")
    assert (run["status"], run["error"], _status(db, A)) == ("failed", "RuntimeError: the voice stopped", "failed")
    assert notifications.outage_of(db, "run_old") == "Gemini was unavailable"
    item = _item(db, main.RESEARCH_WAIT + ":run_old")
    assert item["title"].startswith("The Re-render waits")
    assert item["actions"][0] == {"text": "🔁 Re-render", "callback_data": f"rerender:{db.run_key('run_old')}"}


# --- R6: a run that waited is no failure, on every reader of runs.status ----------------------------------------------

@pytest.fixture
def waited(held, db):
    """A's research met the 429 and nothing else could be made: one run row, made by the real path with the real
    findings collector."""
    held.saved.clear()
    held.coord._collect_findings = main.PipelineCoordinator._collect_findings.__get__(held.coord)
    held.coord.run_cycle(None, dry_run=True)
    return next(r for r in db.list_recent_runs(limit=5) if r["topic_id"] == A)


def test_health_counts_it_as_waited(waited, db):
    line = control.health_line(db)
    assert "1 run · 0 reached review · 0 failed · 1 waited for Wikimedia" in line and "not recorded" not in line


def test_the_ledger_files_no_finding_and_the_digest_says_it_waited(waited, db):
    from src import improve
    improve.ensure_schema(db)
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
        assert [r[0] for r in conn.execute("SELECT outcome FROM audit_runs")] == [control.WAITED]
    digest = improve.digest_text(db)
    assert "1 run waited for Wikimedia: no fault" in digest and "Runs stopped" not in digest


def test_the_dashboard_status_and_history_say_it_waited(waited, db):
    dashboard = control.dashboard_text_and_buttons(db)[0]
    assert "Last run failed" not in dashboard and "Re-render" not in dashboard
    status = control.make_command_handler(db, lambda: None, lambda: "")("v2.figures", "")
    status = status[0] if isinstance(status, tuple) else status
    assert "🗓 Waited for Wikimedia, not made" in status
    text, _ = control.history_details(db, db.run_key(waited["run_id"]))
    assert "It waited, it did not fail" in text and "Why it was blocked" not in text and "How it did" not in text


def test_it_stands_in_for_no_other_run_of_its_topic(held, db, tmp_path):
    from src import retention
    db.create_run("run_first", A)
    db.update_run("run_first", "regenerate", master_video_path=tmp_path / "m.mp4")
    db.create_run("run_waited", A)
    db.update_run("run_waited", control.WAITED)
    assert db.newer_run("run_first") is None
    assert [r["run_id"] for r in control.rerenderable_runs(db)] == ["run_first"]
    assert list(retention.remake_reuses(db, tmp_path)) == ["run_first"]
    assert "run_waited" not in retention.protected_runs(db)
    db.record_topic_status(A, "in_production")
    assert control.stale_topics(db) == {A: "regenerate"}
    assert db.topic_in_play(B) and not [t for t in db.list_all_topics() if t["status"] == "failed"]


# --- R7: a new version that waits keeps its reason, its count and its way back ----------------------------------------

@pytest.fixture
def sent_back(held, db, tmp_path, monkeypatch):
    """A's run, sent back with Regenerate hours ago for a reason with a note; its topic marked in production."""
    db.create_run("run_v1", A)
    (tmp_path / "run_v1").mkdir()
    db.update_run("run_v1", "regenerate", master_video_path=tmp_path / "run_v1" / "m.mp4",
                  script_payload={"title": "First"})
    db.record_topic_status(A, "in_production")
    db.set_setting("decision_reason:run_v1", json.dumps({"reason": "facts", "text": "the date is wrong",
                                                         "decision": "regenerate"}))
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = 'run_v1'",
                     ((datetime.now(UTC) - timedelta(hours=3)).isoformat(),))
    monkeypatch.setattr(held.coord.telegram_bot, "is_configured", lambda: False)
    return "run_v1"


@pytest.mark.parametrize("running", [True, False])   # refused at once, or stopped by its own research
def test_a_new_version_waits_with_the_button_that_asks_for_it_again(held, db, sent_back, running):
    from src import notice_conditions
    if running:
        held.hold(24)
    assert held.coord.regenerate_from(sent_back, dry_run=True)["status"] == control.WAITED
    key = f"{main.RESEARCH_WAIT}:{sent_back}"
    item = _item(db, key)
    assert item["title"] == "The new version waits for Wikimedia" and item["run_id"] == sent_back
    assert item["actions"][0] == {"text": "🔁 Make the new version",
                                  "callback_data": f"rerender:{db.run_key(sent_back)}"}
    assert "Your reason is kept" in item["body"]
    # no version is used up, by the run sent back or by the try
    assert all(control.regenerations_of(db, r["run_id"]) == 0 for r in db.list_recent_runs(limit=9))
    # the item, Queue and the reconcile agree: it waits, and nothing else takes its topic
    assert _status(db, A) == "in_production"
    assert "a new version, which waits for Wikimedia" in control.stale_words(db, A, control.stale_topics(db)[A])
    notice_conditions.sync(db)
    assert [k for k in held.items() if sent_back in k] == [key]
    assert main.release_unstarted_regenerations(db) == []
    # tapped while the hold runs: refused, nothing changed
    refusal = held.coord.rerender_refusal(sent_back)
    assert refusal.startswith("It waits for Wikimedia until") and "Nothing was changed" in refusal


def test_asked_again_after_the_hold_it_is_made_with_the_same_reason(held, db, sent_back):
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    held.ap._held_until, held.limited = None, False
    from src.db import PipelineDatabase
    PipelineDatabase().set_setting(held.ap.RATE_LIMIT_SETTING, "")
    assert held.coord.rerender_refusal(sent_back) is None
    assert held.coord.remake_args(sent_back) == ["--regenerate-from", sent_back, "--topic-id", A]
    seen = []
    produce = held.coord._produce_and_publish

    def made(topic, run_id, *a, **k):
        seen.append((dict(held.coord._operator_feedback), control.regenerations_of(db, run_id)))
        return produce(topic, run_id, *a, **k)
    held.coord._produce_and_publish = made
    held.coord.regenerate_from(sent_back, dry_run=True)
    ((feedback, count),) = seen
    assert (feedback["reason"], feedback["text"], feedback["from_run"], count) == (
        "facts", "the date is wrong", sent_back, 1)
    assert not [k for k in held.items() if k.startswith(main.RESEARCH_WAIT)]


def test_the_queue_s_next_pick_leaves_a_waiting_version_to_its_button(held, db, sent_back, monkeypatch):
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    monkeypatch.setattr(db, "ranked_topics", lambda *a, **k: [db.get_topic_by_id(A), db.get_topic_by_id(B)])
    held.saved.add(A)
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == B
    assert f"{main.RESEARCH_WAIT}:{sent_back}" in held.items()


def _hold_ends(held, db):
    held.ap._held_until, held.limited = None, False
    from src.db import PipelineDatabase
    PipelineDatabase().set_setting(held.ap.RATE_LIMIT_SETTING, "")


@pytest.mark.parametrize("ended_first", [False, True])
def test_a_topic_requeued_while_its_version_waits_is_picked_again_and_the_item_closes(held, db, sent_back, ended_first):
    """R8: it stayed out of every pick while the item was open, and the run said no topic had photos."""
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    if ended_first:
        _hold_ends(held, db)
    assert db.requeue_topic(A, stale=True)
    assert held.items() == {} and not control.version_wait(db, sent_back)
    held.saved = {A}                                   # its facts are saved meanwhile
    db.record_topic_status(B, "published")
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == A


def test_a_topic_dropped_after_its_requeue_leaves_no_item_and_is_not_picked(held, db, sent_back):
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    assert db.requeue_topic(A, stale=True) and db.drop_topic(A)
    assert _status(db, A) == "archived" and held.items() == {} and notifications.version_waits(db) == {}
    assert held.coord.run_cycle(None, dry_run=True)["topic_id"] == B


def test_a_status_changed_behind_the_records_back_is_closed_by_the_panels_scan(held, db, sent_back):
    from src import notice_conditions
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'archived' WHERE id = ?", (A,))
    assert not control.version_wait(db, sent_back)     # no reader waits for the scan
    notice_conditions.sync(db)
    assert f"{main.RESEARCH_WAIT}:{sent_back}" not in held.items()


def test_a_manual_render_of_that_topic_is_made_and_closes_the_item(held, db, sent_back):
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    held.coord._operator_feedback = None
    # during the hold: it waits too, and the version's item with its button stays
    assert held.coord.run_cycle(A, dry_run=True, named=True)["status"] == control.WAITED
    waits = {f"research-named:{A}", f"{main.RESEARCH_WAIT}:{sent_back}"}
    assert set(held.items()) == waits
    assert held.coord.run_cycle(B, dry_run=True, named=True)["topic_id"] == B
    assert set(held.items()) == waits          # rc99: another topic's run is no answer: this one starts only when asked
    _hold_ends(held, db)
    assert held.coord.run_cycle(A, dry_run=True, named=True)["topic_id"] == A
    assert held.items() == {} and held.made == [B, A]


def test_with_only_a_waiting_version_left_the_run_says_so(held, db, sent_back):
    from src.db import QueueEmpty
    held.hold(24)
    held.coord.regenerate_from(sent_back, dry_run=True)
    held.coord.db.ranked_topics = lambda *a, **k: [db.get_topic_by_id(A)]
    with pytest.raises(QueueEmpty, match="waits for its new version"):
        held.coord.run_cycle(None, dry_run=True)


def test_a_resumed_run_is_never_marked_waiting_even_when_stopped_half_way(held, db, tmp_path, monkeypatch):
    """Note 1: its real status came back only after the card and the findings; a kill in between hid its Re-render."""
    db.create_run("run_old", A)
    db.update_run("run_old", "timed_out", error="Stopped at its deadline")
    (tmp_path / "run_old").mkdir()
    held.hold(24)
    seen = []
    update = db.update_run
    monkeypatch.setattr(db, "update_run", lambda run_id, status=None, **k: (seen.append(status),
                                                                            update(run_id, status, **k))[1])

    def killed(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(held.coord, "_collect_findings", killed)
    with pytest.raises(KeyboardInterrupt):
        held.coord.resume_run("run_old", dry_run=True)
    run = db.get_run("run_old")
    assert (run["status"], run["error"]) == ("timed_out", "Stopped at its deadline") and control.WAITED not in seen


def test_make_a_new_version_of_a_blocked_booking_changes_nothing_during_a_hold(held, db, tmp_path):
    db.create_run("run_b", A)
    db.update_run("run_b", "scheduled", master_video_path=tmp_path / "m.mp4")
    post = db.add_scheduled_post("run_b", "reel", datetime.now(UTC).isoformat(), [])
    db.update_scheduled_post(post, "blocked", detail={"reasons": ["x"]})
    held.hold(24)
    assert held.coord.prepare_new_version("run_b").startswith("It waits for Wikimedia until")
    assert db.get_run("run_b")["status"] == "scheduled"
    assert [p["status"] for p in db.list_scheduled_posts(("blocked", "cancelled"), run_id="run_b")] == ["blocked"]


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
    assert key == main.RESEARCH_WAIT and "Batch stopped" in said and until_words(held.until) in said
    assert db.get_setting("produce_remaining") == "0"


@pytest.mark.parametrize("running", [True, False])
def test_the_nightly_prebuild_is_one_log_line_and_no_item(held, db, monkeypatch, caplog, running):
    held.saved.clear()
    monkeypatch.setattr(main, "prebuild_candidates", lambda db_, n, waiting=0: [
        db.get_topic_by_id(A), db.get_topic_by_id(B)])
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

@pytest.mark.parametrize("taps, begun, words, count", [
    (["shnot"], ["0"], None, 0), (["ytshort", "rerender"], ["0"], "Re-render", 1),
    (["shnot"], [], "use 🔎 Check YouTube Short first", 1), (["rerender"], [], "if not, tap again", 1),
    # one send had begun (it has its own item), another Short's tap was cut off before its send began: that is said
    (["shnot", "shnot"], ["0"], "use 🔎 Check YouTube Short first", 1),
    (["shnot"], ["77"], "use 🔎 Check YouTube Short first", 1)])   # owed by a tap of another run, settled elsewhere
def test_the_restart_notice_never_says_to_tap_a_short_again(held, db, monkeypatch, taps, begun, words, count):
    from src import posting_view, telegram_state
    bot = held.coord.telegram_bot
    telegram_state.initialize(db)
    bot_id = bot.bot_token.split(":")[0]
    for n, tap in enumerate(taps):   # admitted by a process that is gone
        assert telegram_state.admit(db, bot_id, n, tap)
    with db._conn() as conn:
        conn.execute("UPDATE telegram_transport SET value = json_set(value, '$.pid', 999999) WHERE namespace = 'inbox'")
    for send in begun:
        posting_view.short_owed(db, "run_x", send, True)
    bot._say_interrupted_taps()
    said = held.items().get("taps-interrupted")
    if words is None:
        assert said is None
        return
    assert words in said and "Your tap was lost" in said and count == 1
    assert "Post the YouTube Short" not in said
    assert ("tap again" in said) == ("rerender" in taps)


def test_the_words_of_the_wait_are_json_safe_for_the_launcher(held):
    held.saved.clear()
    held.hold(24)
    result = held.coord.run_cycle(None, dry_run=True)
    assert json.loads(json.dumps(result))["until"] == held.ap.rate_limit_hold().isoformat()
