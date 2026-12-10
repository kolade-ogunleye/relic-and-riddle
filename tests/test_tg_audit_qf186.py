"""QF-186: a run's audit is finalized by run and attempt on every exit (a cancellation, a fact-starved topic, a failure,
a failed resume, a documentary or handed-off review settled after the run's own end). A late card or note is filed
once, under its own run; one run's notes never enter another's."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src import card_ledger, config, improve
from src.db import PipelineDatabase
from src.run_cost import run_context


@pytest.fixture
def coord(tmp_path, monkeypatch):
    import main

    db = PipelineDatabase(tmp_path / "pipeline.db")
    if not db.list_all_topics():
        with db._conn() as conn:
            conn.execute("INSERT INTO topics (id, title, status, updated_at) VALUES (?, ?, 'queued', ?)",
                         ("topic_a", "Topic A", datetime.now(UTC).isoformat()))
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    c.tid = db.list_all_topics()[0]["id"]
    c.health_checker = SimpleNamespace(run_all=lambda **k: {"all_passed": True, "details": {}})
    c.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=lambda: None)
    c.topic_engine = SimpleNamespace(db=db,
                                     get_topic_by_id=lambda tid: {"id": tid, "title": "Topic A", "times_published": 0},
                                     record_status=lambda *a, **k: None, get_next_topic=lambda: None)
    c.telegram_bot = SimpleNamespace(finish_progress_card=lambda *a, **k: False)
    c._finish_progress = lambda *a, **k: None
    c.progress_msg_id = None
    alerts = []
    c._alert = lambda *a, **k: alerts.append(a)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "ping_healthcheck"):
        monkeypatch.setattr(main, name, lambda *a, **k: None)
    monkeypatch.setattr(main, "warn_shipped_changes", lambda *a: None)
    monkeypatch.setattr(main, "claim_run", lambda *a, **k: True)
    monkeypatch.setattr(main, "release_run", lambda *a, **k: None)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    improve._buffer.clear()
    improve._superseded.clear()
    monkeypatch.setattr(improve, "_active_run", None, raising=False)
    yield c
    improve._buffer.clear()


def _findings(db, run_id):
    with db._conn() as conn:
        return [(r["klass"], r["detail"]) for r in conn.execute(
            "SELECT klass, detail FROM findings WHERE run_id IS ? ORDER BY id", (run_id,))]


def _attempts(db, run_id):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT attempt, outcome, finalized_at, late_at FROM audit_runs WHERE run_id = ? ORDER BY attempt",
            (run_id,))]


@pytest.mark.parametrize("exit_kind, outcome", [("cancel", "cancelled"), ("fact_starved", "fact_starved"),
                                                ("failure", "failed")])
def test_every_exit_finalizes_the_attempt_and_its_notes_never_reach_the_next_run(coord, exit_kind, outcome):
    from src.fact_sheet import FactStarvedTopicError
    from src.operator_jobs import JobCancelled

    def produce_a(topic, run_id, run_dir, auto_approve, dry_run, previous_status):
        # a stage's note made in a worker thread that carries no run context: still run A's
        import threading
        t = threading.Thread(target=lambda: improve.note("video.picture_relevance", "beat 3: the A picture",
                                                         source="qa"))
        t.start()
        t.join()
        card_ledger.record(run_id, "cancelled", "⏹ <b>Render cancelled</b> (by -)")
        raise {"cancel": JobCancelled(), "fact_starved": FactStarvedTopicError("2 facts"),
               "failure": RuntimeError("render broke")}[exit_kind]

    coord._produce_and_publish = produce_a
    if exit_kind == "failure":
        with pytest.raises(RuntimeError):
            coord.run_cycle(topic_id=coord.tid, dry_run=True, run_id="run_a")
    else:
        coord.run_cycle(topic_id=coord.tid, dry_run=True, run_id="run_a")

    coord._produce_and_publish = lambda topic, run_id, *a: {"status": "simulated", "run_id": run_id}
    assert coord.run_cycle(topic_id=coord.tid, dry_run=True, run_id="run_b")["status"] == "simulated"

    a = dict(_findings(coord.db, "run_a"))
    assert a["video.picture_relevance"] == "beat 3: the A picture"            # A's note, under A
    assert "ui.placeholder_name" in a                                           # A's cancelled card was audited
    assert not any("A picture" in d for _, d in _findings(coord.db, "run_b"))   # never under B
    assert not _findings(coord.db, None)
    [att] = _attempts(coord.db, "run_a")
    assert (att["attempt"], att["outcome"]) == (1, outcome) and att["finalized_at"]
    assert [x["outcome"] for x in _attempts(coord.db, "run_b")] == ["finished"]


def test_a_failed_resume_is_the_runs_next_attempt_and_files_its_findings(coord):
    import main
    db = coord.db
    db.create_run("run_r", coord.tid)
    run_dir = main.OUTPUT_DIR / "run_r"
    run_dir.mkdir(parents=True)
    improve.begin_attempt(db, "run_r")                                 # the first render
    improve.collect_run(db, "run_r", run_dir, outcome="failed")
    db.update_run("run_r", "failed", error="x", master_video_path=run_dir / "m.mp4")

    def produce(topic, run_id, run_dir, auto_approve, dry_run, previous_status):
        improve.note("voice.take_band", "first take 71.0s: over", source="voice")   # inside the run's context
        raise RuntimeError("render broke again")

    coord._produce_and_publish = produce
    with pytest.raises(RuntimeError):
        coord.resume_run("run_r")
    found = dict(_findings(db, "run_r"))
    assert found["voice.take_band"] == "first take 71.0s: over"
    assert found["run.failed.RuntimeError"] == "RuntimeError: render broke again"
    assert [(x["attempt"], x["outcome"]) for x in _attempts(db, "run_r")] == [(1, "failed"), (2, "failed")]


def test_a_review_settled_after_collection_is_filed_once_under_its_run(coord, monkeypatch):
    """The documentary's review and a review the worker handed to the daemon end after the run was collected: the
    decision card and a note made while acting are filed under that run, once, however often it is finalized; a
    run collected meanwhile takes none of them."""
    import main
    db = coord.db
    for run_id in ("run_doc", "run_other"):
        db.create_run(run_id, coord.tid)
        (main.OUTPUT_DIR / run_id).mkdir(parents=True)
    improve.begin_attempt(db, "run_doc")
    improve.collect_run(db, "run_doc", main.OUTPUT_DIR / "run_doc", outcome="finished")   # the run's own end
    assert _findings(db, "run_doc") == []

    db.record_approval("run_doc", coord.tid)

    def settle(self, run_id, dry_run, resend, on_decided=None):
        db.update_approval_decision(run_id, "approved", "operator")                   # the decision, recorded
        card_ledger.record(run_id, "decision", "✅ <b>Approved</b> (by -)")          # the late receipt
        improve.note("publishing.retry", "YouTube answered 503 once", source="publish")
        improve.collect_run(db, "run_other", main.OUTPUT_DIR / "run_other")         # another run finalized meanwhile
        return {"run_id": run_id, "decision": "approved"}

    monkeypatch.setattr(main.PipelineCoordinator, "_request_approval", settle, raising=False)
    coord.request_approval("run_doc")
    coord.request_approval("run_doc")                                                 # finalized late a second time
    found = _findings(db, "run_doc")
    assert sorted(k for k, _ in found) == ["publishing.retry", "ui.placeholder_name"]  # each once
    assert _findings(db, "run_other") == []
    [att] = _attempts(db, "run_doc")
    assert att["outcome"] == "finished" and att["late_at"]


def test_a_note_made_outside_any_run_is_filed_without_one(coord):
    db = coord.db
    db.create_run("run_x", coord.tid)
    improve.note("script.poll", "nightly idea poll reworded", source="ideas")          # no run is being made
    with run_context("run_x"):
        improve.note("script.trope", "stock phrase", source="structure")
    improve.collect_run(db, "run_x", None)
    assert _findings(db, "run_x") == [("script.trope", "stock phrase")]
    assert _findings(db, None) == [("script.poll", "nightly idea poll reworded")]
