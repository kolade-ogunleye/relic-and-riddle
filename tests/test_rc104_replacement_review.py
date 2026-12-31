"""A failed replacement gives the original video back to its reviewer, exactly once."""
from datetime import UTC, datetime, timedelta

import pytest

from src import recovery
from src.control import REGENERATIONS_PREFIX, regenerations_of

TOPIC = "01_topic"
SOURCE = "original"
NEXT = "replacement"


def _version(db, name, source, n=2):
    db.create_run(name, TOPIC, settings={f"version-of:{name}": source, REGENERATIONS_PREFIX + name: str(n)})
    db.record_topic_status(TOPIC, "in_production", name)


def _master(db, folder, run, content=b"the source video"):
    path = folder / f"{run}_master.mp4"
    path.write_bytes(content)
    db.update_run(run, "pending_approval", master_video_path=path)
    return path


@pytest.fixture
def original(db, tmp_path):
    db.create_run(SOURCE, TOPIC, settings={REGENERATIONS_PREFIX + SOURCE: "1"})
    path = _master(db, tmp_path, SOURCE)
    db.record_approval(SOURCE, TOPIC, 902, window_seconds=3600)
    assert db.update_approval_decision(SOURCE, "regenerate", "operator")
    db.update_run(SOURCE, "regenerate")
    return path


def _restored(db, before):
    assert db.get_run(SOURCE)["status"] == "pending_approval"
    now = db.get_approval(SOURCE)
    assert now["decision"] == "pending" and not now["decided_by"] and not now["decision_timestamp"]
    assert now["revision"] > before["revision"] and not now["telegram_message_id"]
    assert now["expires_at"] > datetime.now(UTC).timestamp()
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]
    assert regenerations_of(db, SOURCE) == 1
    assert not db.claim_publication(SOURCE)


@pytest.mark.parametrize("status", ["failed", "timed_out", "cancelled"])
def test_a_failed_second_replacement_restores_the_source_with_a_fresh_revision(db, original, status):
    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, status, error="A picture repeats.")
    _restored(db, before)
    revision = db.get_approval(SOURCE)["revision"]
    db.update_run(NEXT, status, error="A second report.")
    assert db.get_approval(SOURCE)["revision"] == revision
    assert db.get_run(NEXT)["status"] == status
    assert original.read_bytes() == b"the source video"
    assert recovery.direct(db, datetime.now(UTC) + timedelta(days=1)) is None


def test_reaching_review_transfers_no_decision_and_only_one_video_waits(db, original, tmp_path):
    _version(db, NEXT, SOURCE)
    _master(db, tmp_path, NEXT, b"a newer video")
    db.record_approval(NEXT, TOPIC, 903)
    assert db.get_run(SOURCE)["status"] == db.get_approval(SOURCE)["decision"] == "regenerate"
    assert [run for run, _ in db.waiting_reviews()] == [NEXT]
    assert regenerations_of(db, NEXT) == 2


def test_never_restore_a_missing_master(db, original):
    _version(db, NEXT, SOURCE)
    original.unlink()
    db.update_run(NEXT, "failed")
    assert not db.waiting_reviews()
    assert db.get_run(SOURCE)["status"] == "regenerate"


def test_restart_recovers_the_previous_video_after_a_worker_dies(db, original, monkeypatch):
    import main

    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    assert main.reconcile_interrupted_runs(db) == [NEXT]
    _restored(db, before)


def test_replacement_that_never_starts_honours_the_worker_grace(db, original):
    from src import version_review

    before = db.get_approval(SOURCE)
    assert not version_review.reconcile(db)
    earlier = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision_timestamp=? WHERE run_id=?", (earlier, SOURCE))
        conn.execute("UPDATE runs SET updated_at=? WHERE run_id=?", (earlier, SOURCE))
    assert version_review.reconcile(db) == [SOURCE]
    _restored(db, before)
    with pytest.raises(ValueError, match="changed"):
        _version(db, NEXT, SOURCE)
    assert db.get_run(NEXT) is None and not version_review.reconcile(db)


def test_the_action_opens_the_original_until_a_real_retry_reaches_review(db, original, tmp_path):
    from src import notifications, version_review

    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    action = notifications.failure_actions(db, NEXT)[0]
    assert action == {"text": "Open previous review", "callback_data": f"rvshow:{db.run_key(SOURCE)}"}
    assert len(action["callback_data"].encode()) <= 64
    db.update_run(NEXT, "producing")
    assert version_review.review_button(db, NEXT) == action
    _master(db, tmp_path, NEXT, b"another clip")
    db.record_approval(NEXT, TOPIC, 904)
    assert [run for run, _ in db.waiting_reviews()] == [NEXT]
    assert db.get_run(SOURCE)["status"] == "regenerate"
    assert version_review.review_button(db, NEXT) is None
    assert not db.claim_publication(SOURCE)


def test_a_fresh_decision_cannot_be_taken_away_by_a_late_retry(db, original, tmp_path):
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    db.update_run(NEXT, "producing")
    assert db.update_approval_decision(SOURCE, "rejected", "operator")
    _master(db, tmp_path, NEXT)
    with pytest.raises(ValueError, match="changed"):
        db.record_approval(NEXT, TOPIC, 905)
    assert db.get_approval(NEXT) is None
    assert db.get_approval(SOURCE)["decision"] == "rejected"


@pytest.mark.parametrize("status", ["pending", "blocked", "posting", "published", "unknown"])
def test_posting_activity_wins_over_recovery(db, original, status):
    _version(db, NEXT, SOURCE)
    if status in ("published", "unknown"):
        db.record_publication(TOPIC, SOURCE, "test", status, {})
    else:
        db.add_scheduled_post(SOURCE, "reel", "2027-01-02T17:00:00+00:00", [], status=status)
    db.update_run(NEXT, "failed")
    assert not db.waiting_reviews()
    assert db.get_approval(SOURCE)["decision"] == "regenerate"


def test_an_interrupted_worker_without_a_callback_restores_the_source(db, original, monkeypatch):
    import json
    from src import stage_timer, worker_deadline

    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    db.set_setting(worker_deadline.OWNER_PREFIX + NEXT, json.dumps({"attempt": "dying"}))
    monkeypatch.setattr(stage_timer, "file_findings", lambda *a: None)
    notices = []
    from src import notifications
    monkeypatch.setattr(notifications, "say", lambda callback, text, **kwargs: notices.append((text, kwargs)))
    stopped = worker_deadline.finalize_stopped_worker(db, "dying", lambda *a, **k: None, 45, 3)
    assert stopped == [NEXT]
    text, details = notices[0]
    assert "previous video" in text and "simply made again" not in text
    assert details["actions"][0]["callback_data"] == f"rvshow:{db.run_key(SOURCE)}"
    assert db.get_run(NEXT)["status"] == "timed_out"
    _restored(db, before)


def test_the_older_recovery_record_cannot_reopen_a_different_request(db, original):
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    assert db.update_approval_decision(SOURCE, "regenerate")
    db.update_run(SOURCE, "regenerate")
    _version(db, "another", SOURCE)
    db.update_run(NEXT, "failed")
    assert not db.waiting_reviews()
    db.update_run("another", "failed")
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]


def _panel(db):
    from src import telegram_state

    telegram_state.initialize(db)
    record = {"fingerprint": "original", "video_hash": "proof", "files": {"manifest": "unchanged"},
              "revision": db.get_approval(SOURCE)["revision"]}
    telegram_state.put(db, "review-panel", SOURCE, record)
    return record


@pytest.mark.parametrize("started", [True, False])
def test_a_reopened_manifest_matches_its_new_controls_but_rejects_the_old_buttons(db, original, started):
    from src import telegram_state, version_review

    proof = _panel(db)
    if started:
        _version(db, NEXT, SOURCE)
        db.update_run(NEXT, "failed")
    else:
        with db._conn() as conn:
            assert version_review._restore(conn, SOURCE, "", datetime.now(UTC).isoformat())
    revision = db.get_approval(SOURCE)["revision"]
    assert not db.decide_telegram_review(SOURCE, 902, "approved", "operator", revision=proof["revision"])
    assert revision == proof["revision"] + 1
    assert telegram_state.get(db, "review-panel", SOURCE) == {**proof, "revision": revision}


def test_an_out_of_date_manifest_never_acquires_a_fresh_signature(db, original):
    from src import telegram_state

    proof = {**_panel(db), "revision": -1}
    telegram_state.put(db, "review-panel", SOURCE, proof)
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "cancelled")
    assert telegram_state.get(db, "review-panel", SOURCE) == proof


@pytest.mark.parametrize("retry", [False, True])
def test_a_missing_proxy_cannot_retire_a_good_panel(db, original, tmp_path, monkeypatch, retry):
    from src import notifications, telegram_bot, telegram_state

    _panel(db)
    _version(db, NEXT, SOURCE)
    if retry:
        db.update_run(NEXT, "failed")
        db.update_run(NEXT, "producing")
    _master(db, tmp_path, NEXT)
    bot = telegram_bot.TelegramApprovalBot.__new__(telegram_bot.TelegramApprovalBot)
    bot.db = db
    monkeypatch.setattr(bot, "is_configured", lambda: True)
    monkeypatch.setattr(bot, "_review_window", lambda: {})
    monkeypatch.setattr(notifications, "say", lambda *a, **kw: None)
    assert not bot._record_review(tmp_path / "missing.mp4", tmp_path / "cover.png",
                                  {"topic_id": TOPIC}, NEXT, None)
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]
    assert db.made_again(SOURCE) is None
    panel = telegram_state.get(db, "review-panel", SOURCE)
    assert panel and db.get_approval(SOURCE)["revision"] == panel["revision"]
    db.update_run(NEXT, "failed")
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]


def test_a_retry_cannot_take_the_place_of_an_intervening_request(db, original, tmp_path):
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    db.update_run(NEXT, "producing")
    assert db.update_approval_decision(SOURCE, "regenerate", "operator")
    db.update_run(SOURCE, "regenerate")
    _master(db, tmp_path, NEXT)
    with pytest.raises(ValueError, match="changed"):
        db.record_approval(NEXT, TOPIC, 905)
    _version(db, "another", SOURCE)
    db.update_run("another", "failed")
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]


@pytest.mark.parametrize("capture", [False, True])
def test_a_worker_lost_between_render_and_review_cannot_hide_both_versions(
        db, original, tmp_path, monkeypatch, capture):
    import main

    _panel(db)
    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    _master(db, tmp_path, NEXT)
    if capture:
        db.record_approval(NEXT, TOPIC, only_pending=True)
    assert not main.reconcile_interrupted_runs(db)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *a: 105)
    assert not main.reconcile_interrupted_runs(db)
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *a: None)
    assert main.reconcile_interrupted_runs(db) == [NEXT]
    _restored(db, before)
    assert db.get_run(NEXT)["status"] == "failed"
    assert not db.made_again(SOURCE)
    assert not main.reconcile_interrupted_runs(db)


def test_commit_of_the_delivered_panel_retires_a_restored_source_in_the_same_transaction(
        db, original, tmp_path):
    from src import telegram_state, version_review

    proof = _panel(db)
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    db.update_run(NEXT, "producing")
    _master(db, tmp_path, NEXT)
    revision = db.record_approval(NEXT, TOPIC, only_pending=True)
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]
    assert db.made_again(SOURCE) is None
    now = datetime.now(UTC).isoformat()
    with pytest.raises(RuntimeError):
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            telegram_state.put(db, "review-panel", NEXT, {**proof, "revision": revision}, conn=conn)
            version_review.delivered(conn, NEXT, now)
            raise RuntimeError("interrupted write")
    assert not telegram_state.get(db, "review-panel", NEXT)
    assert [run for run, _ in db.waiting_reviews()] == [SOURCE]
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        telegram_state.put(db, "review-panel", NEXT, {**proof, "revision": revision}, conn=conn)
        version_review.delivered(conn, NEXT, now)
    assert [run for run, _ in db.waiting_reviews()] == [NEXT]
    assert db.made_again(SOURCE) == NEXT


@pytest.mark.parametrize("decision", ["approved", "rejected", "regenerate"])
def test_every_explicit_cli_answer_can_resume_even_before_the_panel_commits(
        db, original, tmp_path, monkeypatch, decision):
    from types import SimpleNamespace

    import main
    from src import version_review

    _version(db, NEXT, SOURCE)
    _master(db, tmp_path, NEXT)
    db.record_approval(NEXT, TOPIC, only_pending=True)
    assert db.get_setting(version_review.UNDELIVERED + NEXT) == SOURCE
    assert db.update_approval_decision(NEXT, decision, decided_by="cli")
    assert not db.get_setting(version_review.UNDELIVERED + NEXT)
    assert not db.get_setting(version_review.PREFIX + SOURCE)
    followed = []
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *args: None)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    assert not main.reconcile_interrupted_runs(db)
    coordinator = SimpleNamespace(db=db, schedule_posts=True)
    assert main.resume_reviews(coordinator, lambda run, **kw: followed.append(run), decided_only=True) == [NEXT]
    assert followed == [NEXT]
    assert db.get_approval(NEXT)["decision"] == decision
    assert not db.waiting_reviews()


def test_expired_undelivered_review_can_recover_after_a_worker_exit(db, original, tmp_path, monkeypatch):
    import main

    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    _master(db, tmp_path, NEXT)
    db.record_approval(NEXT, TOPIC, only_pending=True)
    assert db.update_approval_decision(NEXT, "timeout", decided_by="system")
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *args: None)
    assert main.reconcile_interrupted_runs(db) == [NEXT]
    _restored(db, before)
    assert not main.reconcile_interrupted_runs(db)


@pytest.mark.parametrize("stage", ["render", "panel", "source back", "asked again", "already booked"])
def test_a_failed_replacement_can_retry_if_the_original_file_is_gone(
        db, original, tmp_path, stage):
    from src import version_review

    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    original.unlink()
    if stage == "panel":
        _master(db, tmp_path, NEXT)
        db.record_approval(NEXT, TOPIC, only_pending=True)
        version_review.undelivered(db, NEXT, db.get_approval(NEXT)["revision"])
    else:
        db.update_run(NEXT, "failed")
        db.update_run(NEXT, "producing")
    assert not db.waiting_reviews()
    if stage == "source back":
        original.write_bytes(b"the source video")
        db.update_run(NEXT, "failed")
        _restored(db, before)
        return
    if stage == "asked again":
        db.update_run(SOURCE, "regenerate")
    if stage == "already booked":
        db.add_scheduled_post(SOURCE, "reel", "2027-01-02T17:00:00+00:00", [], status="pending")
    _master(db, tmp_path, NEXT)
    if stage in ("asked again", "already booked"):
        with pytest.raises(ValueError, match="changed"):
            db.record_approval(NEXT, TOPIC, 914)
        return
    db.record_approval(NEXT, TOPIC, 914)
    assert [run for run, _ in db.waiting_reviews()] == [NEXT]
    assert db.get_approval(NEXT)["decision"] == "pending"
    assert db.get_approval(SOURCE)["decision"] == "regenerate"


@pytest.mark.parametrize("action", ["deadline", "panel", "cli", "live", "restart"])
def test_a_stale_producer_snapshot_cannot_erase_a_newer_outcome(
        db, original, tmp_path, monkeypatch, action):
    import json

    import main
    from src import process_state

    _version(db, NEXT, SOURCE)
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "owner_pid": 41, "owner_identity": "dead"}))
    snapshots = []

    def changed(pid):
        assert pid == 41
        if action == "deadline":
            db.update_run(NEXT, "timed_out")
        elif action == "restart":
            db.update_run(NEXT, "producing")
        elif action == "live":
            db.record_approval(NEXT, TOPIC)
            assert db.update_approval_decision(NEXT, "approved", decided_by="cli")
        else:
            _master(db, tmp_path, NEXT)
            db.record_approval(NEXT, TOPIC, 918 if action == "panel" else None)
            if action == "cli":
                assert db.update_approval_decision(NEXT, "approved", decided_by="cli")
        snapshots.append((db.get_run(NEXT), db.get_approval(NEXT), db.get_approval(SOURCE)))
        return None

    monkeypatch.setattr(process_state, "identity", changed)
    assert not main.reconcile_interrupted_runs(db)
    assert snapshots == [(db.get_run(NEXT), db.get_approval(NEXT), db.get_approval(SOURCE))]
    assert db.get_setting("active_progress")


def test_timeout_history_opens_the_same_previous_review_as_the_notice(db, original):
    from src import control

    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "timed_out", error="The worker stopped at its deadline.")
    text, rows = control.history_details(db, db.run_key(NEXT))
    assert "previous video" in text and "simply made again" not in text
    assert rows[0][0]["callback_data"] == f"rvshow:{db.run_key(SOURCE)}"
    assert db.update_approval_decision(SOURCE, "rejected", "operator")
    _, rows = control.history_details(db, db.run_key(NEXT))
    assert not any(b["callback_data"].startswith("rvshow:") for row in rows for b in row)


def test_one_dead_progress_record_does_not_hide_a_second_abandoned_render(db, monkeypatch):
    import json

    import main
    from src import process_state

    for run in (SOURCE, NEXT):
        db.create_run(run, TOPIC)
    db.set_setting("active_progress", json.dumps({"run_id": SOURCE, "owner_pid": 41}))
    monkeypatch.setattr(process_state, "identity", lambda pid: None)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    assert set(main.reconcile_interrupted_runs(db)) == {SOURCE, NEXT}
    assert not db.get_setting("active_progress")


def test_a_new_progress_owner_during_the_check_keeps_the_producer(db, monkeypatch):
    import json

    import main
    from src import process_state

    db.create_run(SOURCE, TOPIC)
    db.set_setting("active_progress", json.dumps({"run_id": SOURCE, "owner_pid": 41}))

    def turnover(pid):
        db.set_setting("active_progress", json.dumps({"run_id": SOURCE, "owner_pid": 48}))
        return None

    monkeypatch.setattr(process_state, "identity", turnover)
    assert not main.reconcile_interrupted_runs(db)
    assert db.get_run(SOURCE)["status"] == "producing"
    assert json.loads(db.get_setting("active_progress"))["owner_pid"] == 48


@pytest.mark.parametrize("state", ["failed", "timed_out", "timeout", "waiting"])
def test_starting_over_invalidates_every_button_from_the_earlier_cut(db, tmp_path, monkeypatch, state):
    import main

    db.create_run(NEXT, TOPIC)
    _master(db, tmp_path, NEXT)
    revision = db.record_approval(NEXT, TOPIC, 777)
    if state == "timeout":
        assert db.update_approval_decision(NEXT, "timeout", "system")
    elif state != "waiting":
        assert db.update_approval_decision(NEXT, "approved", "cli")
    db.update_run(NEXT, "timed_out" if state == "timed_out" else "failed")
    db.reset_approval(NEXT)
    db.update_run(NEXT, "producing")
    binding = db.get_approval(NEXT)
    assert binding["telegram_message_id"] is None and binding["expires_at"] is None
    assert binding["revision"] > revision and binding["decision"] == "pending"
    assert not db.decide_telegram_review(NEXT, 777, "rejected", "tap", revision=revision)
    assert not db.decide_telegram_review(NEXT, 777, "approved", "tap")
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    assert main.reconcile_interrupted_runs(db) == [NEXT]
    assert db.get_run(NEXT)["status"] == "failed"
    _master(db, tmp_path, NEXT)
    current = db.record_approval(NEXT, TOPIC, 777, only_pending=True)
    assert current > binding["revision"]
    assert not db.decide_telegram_review(NEXT, 777, "approved", "tap", revision=revision)
    assert db.decide_telegram_review(NEXT, 777, "rejected", "tap", revision=current)


def test_the_owner_record_alone_protects_a_concurrent_retry(db, original, monkeypatch):
    import json

    import main
    from src import process_state, worker_deadline

    _version(db, NEXT, SOURCE)
    owner = main.RUN_OWNER_PREFIX + NEXT
    start = worker_deadline.STARTED_PREFIX + NEXT
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "owner_pid": 66}))
    db.set_setting(owner, json.dumps({"pid": 101, "identity": "old"}))

    def changed(pid):
        if pid == 101:
            db.set_setting(owner, json.dumps({"pid": 303, "identity": "new"}))
            db.set_setting(start, "new deadline")
        return None

    monkeypatch.setattr(process_state, "identity", changed)
    assert not main.reconcile_interrupted_runs(db)
    assert db.get_run(NEXT)["status"] == "producing"
    assert db.get_approval(SOURCE)["decision"] == "regenerate"
    assert json.loads(db.get_setting(owner))["pid"] == 303
    assert db.get_setting(start) == "new deadline"


@pytest.mark.parametrize("current", [True, False])
def test_a_later_abandoned_attempt_is_reconciled_before_the_previous_review(
        db, original, monkeypatch, current):
    import json

    import main
    from src import process_state

    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    for run in ("another", "last"):
        db.create_run(run, TOPIC)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    if current:
        db.set_setting(main.RUN_OWNER_PREFIX + "last", json.dumps({"pid": 714, "identity": "live"}))
    monkeypatch.setattr(process_state, "identity", lambda pid: "live" if pid == 714 else None)
    stopped = main.reconcile_interrupted_runs(db)
    if current:
        assert db.get_run("last")["status"] == "producing"
        assert not db.waiting_reviews() and sorted(stopped) == sorted([NEXT, "another"])
    else:
        assert sorted(stopped) == sorted([NEXT, "another", "last"])
        _restored(db, before)


@pytest.mark.parametrize("state", ["live", "unknown", "young", "published", "review", "gone"])
def test_cleanup_cannot_reassign_a_more_recent_run_and_revisits_a_deferred_review(
        db, original, tmp_path, monkeypatch, state):
    import json

    import main
    from src import process_state
    from src.topic_engine import TopicEngine

    engine = TopicEngine(db)
    before = db.get_approval(SOURCE)
    _version(db, NEXT, SOURCE)
    for run in ("intervening", "last"):
        db.create_run(run, TOPIC)
        engine.record_status(TOPIC, "in_production", run)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at='2001-01-01T00:00:00+00:00' WHERE run_id<>?", ("last",))
    if state == "published":
        db.update_run("last", "published")
        engine.record_status(TOPIC, state, "last")
    elif state == "review":
        _master(db, tmp_path, "last")
        db.record_approval("last", TOPIC, 903)
    if state in ("live", "unknown"):
        db.set_setting(main.RUN_OWNER_PREFIX + "last", json.dumps({"pid": 714, "identity": "live"}))
        monkeypatch.setattr(process_state, "identity", lambda pid: state if pid == 714 else None)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 120 if state == "young" else 0)
    stopped = main.reconcile_interrupted_runs(db, engine)
    assert set(stopped) == ({NEXT, "intervening", "last"} if state == "gone" else {NEXT, "intervening"})
    row = db.get_topic_by_id(TOPIC) or {}
    assert row["last_run_id"] == "last"
    if state != "gone":
        assert row["status"] == ("published" if state == "published" else "in_production")
        assert db.get_approval(SOURCE)["decision"] == "regenerate"
        if state in ("published", "review"):
            assert not main.reconcile_interrupted_runs(db, engine)
            assert db.get_approval(SOURCE)["decision"] == "regenerate"
            return
        monkeypatch.setattr(process_state, "identity", lambda pid: None)
        monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
        assert main.reconcile_interrupted_runs(db, engine) == ["last"]
    _restored(db, before)
    assert not main.reconcile_interrupted_runs(db, engine)
    latest = db.get_topic_by_id(TOPIC) or {}
    assert (latest["status"], latest["last_run_id"]) == ("queued", "last")


@pytest.mark.parametrize("cut,state", [("failed", "failed"), ("timed_out", "queued")])
@pytest.mark.parametrize("kind", ["pending", "waiting", "unknown", "published", "cancelled", "expired"])
@pytest.mark.parametrize("retry", ["version", "resume"])
def test_a_retry_note_cannot_displace_a_booking_on_the_failed_attempt(db, cut, state, kind, retry):
    """The booking and the retry note can be written in either order, including before an upgrade."""
    from src.db import PipelineDatabase

    db.create_run(SOURCE, TOPIC)
    db.update_run(SOURCE, "regenerate")
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, cut, error="interrupted during handoff")
    db.record_topic_status(TOPIC, state, NEXT)
    now = datetime.now(UTC)
    if kind in ("published", "unknown"):
        db.record_publication(TOPIC, NEXT, "facebook", kind, {})
    else:
        db.add_scheduled_post(NEXT, "reel", (now + timedelta(days=2)).isoformat(), [], status=kind)
    hold = kind not in ("cancelled", "expired")
    row = {"run": NEXT, "state": recovery.AGAIN, "cause": recovery.CRASH,
           "due": now.isoformat(), retry: SOURCE if retry == "version" else True}
    recovery._keep(db, TOPIC, row)
    db = PipelineDatabase(db.db_path)
    assert not recovery.due_again(db, now)
    expected = None if hold else {"topic": TOPIC, retry: SOURCE if retry == "version" else NEXT}
    assert recovery.direct(db, now) == expected
    recovery._keep(db, TOPIC, None)
    if hold:
        assert recovery.note(db, NEXT, now) is None
        recovery.sweep(db, now)
        assert not recovery.record(db, TOPIC)
        assert not recovery.direct(db, now + timedelta(days=1))


@pytest.mark.parametrize("owner", [SOURCE, NEXT])
@pytest.mark.parametrize("kind", ["pending", "waiting", "published", "unknown", "expired", "cancelled", "review"])
@pytest.mark.parametrize("late", [True, False])
def test_resume_rechecks_the_replacement_and_original_before_any_writes(
        db, tmp_path, monkeypatch, original, owner, kind, late):
    from types import SimpleNamespace

    import main
    from src import resume_points

    _version(db, NEXT, SOURCE)
    db.record_approval(NEXT, TOPIC, 701)
    assert db.update_approval_decision(NEXT, "approved", "tester")
    db.update_run(NEXT, "failed", error="stopped")
    (tmp_path / NEXT).mkdir()
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(resume_points, "worth_resuming", lambda *a: True)
    monkeypatch.setattr(main, "resume_mode", lambda *a: False)
    monkeypatch.setattr(main.notifications, "outage_of", lambda *a: None)
    before = db.get_approval(NEXT)
    calls = []
    monkeypatch.setattr(main, "claim_run", lambda *a: calls.append(NEXT))

    class AtRender(Exception):
        pass

    def record(*args, **kwargs):
        raise AtRender

    def evidence():
        if kind in ("published", "unknown"):
            db.record_publication(TOPIC, owner, "facebook", kind, {})
        elif kind != "review":
            db.add_scheduled_post(owner, "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [], status=kind)

    def read(tid):
        if late:
            evidence()
        return db.get_topic_by_id(tid)

    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    monkeypatch.setattr(coord, "topic_engine", SimpleNamespace(get_topic_by_id=read, record_status=record),
                        raising=False)
    if not late:
        evidence()
    held = kind not in ("expired", "cancelled", "review")
    assert bool(coord.rerender_refusal(NEXT)) == (held and not late)
    if held:
        with pytest.raises(main.ResumeRefused, match="Posting"):
            coord.resume_run(NEXT)
        assert not calls and db.get_run(NEXT)["status"] == "failed"
        assert db.get_approval(NEXT) == before
        assert "Posting" in str(coord.rerender_refusal(NEXT))
    else:
        with pytest.raises(AtRender):
            coord.resume_run(NEXT)
        assert calls == [NEXT] and db.get_run(NEXT)["status"] == "producing"
        assert db.get_approval(NEXT)["decision"] == "pending"


@pytest.mark.parametrize("change", ["approved", "rejected", "regenerate", "new_ticket", "lost_link",
                                    "publishing", "publish_unknown", "unchanged"])
def test_a_resume_rechecks_the_sources_current_decision_before_claiming(
        db, original, tmp_path, monkeypatch, change):
    import main
    from src import resume_points, version_review

    _version(db, NEXT, SOURCE)
    # No Telegram message reached the reviewer. A delivered review transfers the decision to NEXT.
    db.record_approval(NEXT, TOPIC)
    db.update_run(NEXT, "failed", error="stopped")
    (tmp_path / NEXT).mkdir()
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(resume_points, "worth_resuming", lambda *a: True)
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    assert not coord.rerender_refusal(NEXT)
    assert db.get_approval(SOURCE)["decision"] == "pending"
    if change in ("publishing", "publish_unknown"):
        assert db.update_approval_decision(SOURCE, "approved", "operator")
        assert db.claim_publication(SOURCE)
        if change == "publish_unknown":
            db.update_run(SOURCE, change)
    elif change == "new_ticket":
        db.set_setting(version_review.PREFIX + SOURCE, "starting")
    elif change == "lost_link":
        db.set_setting(version_review.VERSION + NEXT, "")
    elif change != "unchanged":
        assert db.update_approval_decision(SOURCE, change, "operator")
    before = [db.get_approval(x) for x in (SOURCE, NEXT)]
    problem = db.begin_resume(NEXT)
    if change == "unchanged":
        assert not problem and db.get_run(NEXT)["status"] == "producing"
        assert db.get_approval(SOURCE) == before[0]
    else:
        assert problem and coord.rerender_refusal(NEXT) == problem
        assert db.get_run(NEXT)["status"] == "failed"
        assert [db.get_approval(x) for x in (SOURCE, NEXT)] == before


@pytest.mark.parametrize("evidence", ["pending", "waiting", "blocked", "published", "unknown", "publishing",
                                      "publish_unknown"])
@pytest.mark.parametrize("how", ["stage", "supervisor", "restart"])
def test_a_stopped_replacement_cannot_requeue_a_linked_upload(
        db, original, monkeypatch, tmp_path, how, evidence):
    import json

    import main
    from src import config, stage_timer, worker_deadline
    from src.db import PipelineDatabase, STALE_PRODUCTION_HOURS

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    _version(db, NEXT, SOURCE)
    if evidence in ("published", "unknown"):
        db.record_publication(TOPIC, SOURCE, "facebook", evidence, {})
    elif evidence in ("publishing", "publish_unknown"):
        db.update_run(SOURCE, evidence)
    else:
        db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [],
                              status=evidence)
    if how == "stage":
        db.update_run(NEXT, "timed_out")
        assert not worker_deadline.requeue_topic(db, db.get_run(NEXT))
    elif how == "supervisor":
        db.set_setting(worker_deadline.OWNER_PREFIX + NEXT, json.dumps({"attempt": "dying"}))
        monkeypatch.setattr(stage_timer, "file_findings", lambda *a: None)
        assert worker_deadline.finalize_stopped_worker(db, "dying", lambda *a, **k: None, 45, 3) == [NEXT]
    else:
        monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
        assert main.reconcile_interrupted_runs(db) == [NEXT]
    assert db.get_topic_by_id(TOPIC)["status"] != "queued"
    # A stale worker and an older build which already returned the topic must both remain safe on restart.
    then = datetime.now(UTC) - timedelta(hours=STALE_PRODUCTION_HOURS + 1)
    for state in ("in_production", "queued"):
        with db._conn() as conn:
            conn.execute("UPDATE topics SET status=?, updated_at=? WHERE id=?", (state, then.isoformat(), TOPIC))
        reopened = PipelineDatabase(db.db_path)
        assert "Posting" in reopened.topic_holds(lasting=True)[TOPIC]
        assert TOPIC not in {t["id"] for t in reopened.ranked_topics()}


@pytest.mark.parametrize("kind", ["publishing", "publish_unknown", "open", "retrying", "marker", "failed"])
def test_a_posting_claim_or_choice_after_selection_wins_before_any_new_work(db, kind):
    db.create_run(SOURCE, TOPIC)
    db.update_run(SOURCE, "regenerate")
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed", error="interrupted")
    db.record_topic_status(TOPIC, "failed", NEXT)
    now = datetime.now(UTC)
    recovery._keep(db, TOPIC, {"run": NEXT, "state": recovery.AGAIN, "cause": recovery.CRASH,
                               "due": now.isoformat(), "version": SOURCE})
    assert recovery.direct(db, now) == {"topic": TOPIC, "version": SOURCE}
    if kind == "marker":
        db.set_setting(recovery.POST_FAILED + NEXT, "1")
    elif kind == "failed":
        db.record_publication(TOPIC, NEXT, "facebook", "failed", {})
    else:
        assert db.claim_publication(NEXT)
        if kind != "publishing":
            db.update_run(NEXT, "publish_unknown")
        if kind in db.CHOICE_HOLDS:
            assert db.settle_upload_answer(NEXT, False)["settled"]
            if kind == "retrying":
                db.set_setting(db.NOT_POSTED_PREFIX + NEXT, kind)
    assert recovery.direct(db, now) is None
    with pytest.raises(ValueError, match="Posting"):
        _version(db, "third", SOURCE)
    assert not db.get_run("third")


def _uncontested(db, run, monkeypatch):
    import main
    from src.review_evidence import ReviewEvidence

    assert not db.made_again(run) and not db.made_again(run, video=True) and not db.made_again(run, posting=True)
    assert not ReviewEvidence.load(db, run).again
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    monkeypatch.setattr(c, "_require_binding", lambda *a: None)

    class FollowingGate(Exception):
        pass

    def proceed(*args):
        raise FollowingGate

    monkeypatch.setattr(c, "_need_second_check", proceed)
    with pytest.raises(FollowingGate):
        c._require_release(db.get_run(run), recheck=False)


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
@pytest.mark.parametrize("owner", [SOURCE, NEXT])
@pytest.mark.parametrize("late", [False, True])
def test_an_independent_facebook_receipt_does_not_take_the_episodes_review(
        db, original, kind, owner, late, tmp_path, monkeypatch):
    _version(db, NEXT, SOURCE)
    if late:
        db.update_run(NEXT, "failed")
    db.record_publication(TOPIC, owner, f"upload-post:{kind}", "published", {})
    if not late:
        db.update_run(NEXT, "failed")
    assert db.get_approval(SOURCE)["decision"] == "pending"
    _uncontested(db, SOURCE, monkeypatch)
    assert not db.begin_resume(NEXT)
    _master(db, tmp_path, NEXT, b"another version")
    db.record_approval(NEXT, TOPIC, 803)
    _uncontested(db, NEXT, monkeypatch)


def _ready_after_restart(db, ready):
    from src.db import PipelineDatabase

    again = PipelineDatabase(db.db_path)
    assert (TOPIC in {t["id"] for t in again.ranked_topics()}) == ready
    assert (TOPIC in again.topic_holds(lasting=True)) != ready


@pytest.mark.parametrize("change", ["booked", "unknown", "failed", "another_worker", "unchanged"])
def test_an_ordinary_worker_must_still_own_a_clear_queue_pick_at_claim(db, change):
    db.create_run(SOURCE, TOPIC)
    db.update_run(SOURCE, "failed")
    db.record_topic_status(TOPIC, "queued", SOURCE)
    assert TOPIC in {t["id"] for t in db.ranked_topics()}
    if change == "booked":
        db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [])
    elif change == "another_worker":
        db.record_topic_status(TOPIC, "in_production", SOURCE)
    elif change != "unchanged":
        db.record_publication(TOPIC, SOURCE, "upload-post", change, {})
    if change == "unchanged":
        db.create_run("fresh", TOPIC, check_queue=True)
        assert db.get_run("fresh")["status"] == "producing"
    else:
        with pytest.raises(ValueError, match="no longer ready"):
            db.create_run("fresh", TOPIC, settings={"run_mode:fresh": "live"}, check_queue=True)
        assert not db.get_run("fresh") and not db.get_setting("run_mode:fresh")


@pytest.mark.parametrize("decision", ["approved", "rejected", "regenerate", "starting", "settled"])
def test_a_restored_decision_also_stops_a_fresh_ordinary_worker(db, original, decision):
    from src import worker_deadline

    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "timed_out")
    assert worker_deadline.requeue_topic(db, db.get_run(NEXT))
    answer = {"starting": "regenerate", "settled": "rejected"}.get(decision, decision)
    assert db.update_approval_decision(SOURCE, answer, "operator")
    if decision in ("starting", "settled"):
        db.update_run(SOURCE, answer)
    if decision == "settled":
        db.record_topic_status(TOPIC, "rejected", SOURCE)
        assert db.requeue_topic(TOPIC)
    assert db.begin_resume(NEXT)
    _ready_after_restart(db, decision == "settled")


@pytest.mark.parametrize("kind", ["pending", "unknown", "published", "failed", "cancelled", "none"])
def test_the_first_replacement_rechecks_its_original_before_work(db, original, kind):
    if kind in ("pending", "cancelled"):
        db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [],
                              status=kind)
    elif kind != "none":
        db.record_publication(TOPIC, SOURCE, "upload-post", kind, {})
    if kind in ("none", "cancelled"):
        _version(db, NEXT, SOURCE)
        assert db.get_run(NEXT)["status"] == "producing"
    else:
        with pytest.raises(ValueError, match="Posting"):
            _version(db, NEXT, SOURCE)
        assert not db.get_run(NEXT) and not db.get_setting(f"version-of:{NEXT}")


@pytest.mark.parametrize("state", ["cancelled", "waiting_research"])
@pytest.mark.parametrize("event", ["appointment", "receipt", "cancelled"])
def test_the_ordinary_queue_checks_the_link_after_an_interruption(db, original, state, event):
    _version(db, NEXT, SOURCE)
    if event == "receipt":
        db.record_publication(TOPIC, SOURCE, "upload-post", "unknown", {})
    else:
        db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [],
                              status="pending" if event == "appointment" else "cancelled")
    db.update_run(NEXT, state)
    db.record_topic_status(TOPIC, "queued", NEXT)
    if event == "cancelled":
        assert db.get_approval(SOURCE)["decision"] == "pending"
    _ready_after_restart(db, False)


@pytest.mark.parametrize("evidence", ["marker", "failed"])
@pytest.mark.parametrize("action", ["auto", "stale", "requeue", "bump", "late"])
def test_a_failed_send_waits_for_a_deliberate_return_to_the_queue(db, original, tmp_path, evidence, action):
    _version(db, NEXT, SOURCE)
    _master(db, tmp_path, NEXT)
    db.record_approval(NEXT, TOPIC, 721)
    db.update_run(NEXT, "failed", error="worker interrupted")
    now = datetime.now(UTC)
    db.record_topic_status(TOPIC, "queued", NEXT)
    recovery._keep(db, TOPIC, {"run": NEXT, "state": recovery.AGAIN, "cause": recovery.CRASH,
                               "due": now.isoformat(), "version": SOURCE})

    def failed():
        if evidence == "marker":
            db.set_setting(recovery.POST_FAILED + NEXT, "1")
        else:
            db.record_publication(TOPIC, NEXT, "upload-post", "failed", {})

    failed()
    assert recovery.direct(db, now) is None
    if action != "auto":
        db.record_topic_status(TOPIC, "in_production" if action == "stale" else "failed", NEXT)
        if action == "bump":
            assert db.bump_topic(TOPIC)
        else:
            assert db.requeue_topic(TOPIC, stale=action == "stale")
    if action == "late":
        failed()
    _ready_after_restart(db, action in ("requeue", "bump"))


@pytest.mark.parametrize("channel", ["upload-post", "coordinator", "instagram-graph", "facebook-page"])
@pytest.mark.parametrize("event", ["answer", "open", "retrying", "late", "other", "published", "address"])
def test_an_answered_unknown_only_releases_its_own_earlier_reel(db, channel, event):
    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, "approved")
    assert db.claim_publication(NEXT)
    payload = {"post_ids": {"facebook": "confirmed"}} if event == "address" else {}
    db.record_publication(TOPIC, NEXT, channel, "unknown", payload)
    if event in ("other", "published"):
        if event == "other":
            db.record_publication(TOPIC, NEXT, "upload-post:carousel", "unknown", {})
        else:
            db.record_publication(TOPIC, NEXT, "facebook-page", "published", {})
    db.update_run(NEXT, "publish_unknown")
    assert db.settle_upload_answer(NEXT, False)["settled"]
    if event in ("open", "retrying"):
        if event == "retrying":
            assert db.choose_not_posted(NEXT, event) is None
        db.record_topic_status(TOPIC, "queued", NEXT)
    else:
        assert db.choose_not_posted(NEXT, "requeued") is None
    if event == "late":
        db.record_publication(TOPIC, NEXT, channel, "unknown", {})
    _ready_after_restart(db, event == "answer")


@pytest.mark.parametrize("answer", ["pending", "approved", "rejected", "regenerate"])
def test_a_renewed_first_review_waits_for_the_worker_to_settle_the_choice(db, tmp_path, answer):
    _first_panel(db, tmp_path)
    if answer != "pending":
        assert db.update_approval_decision(SOURCE, answer, "operator")
    _ready_after_restart(db, False)
    with pytest.raises(ValueError, match="no longer ready"):
        db.create_run("fresh", TOPIC, check_queue=True)


def _first_panel(db, tmp_path):
    db.create_run(SOURCE, TOPIC)
    db.record_topic_status(TOPIC, "in_production", SOURCE)
    _master(db, tmp_path, SOURCE)
    db.record_approval(SOURCE, TOPIC, 901)
    assert db.mark_review_stale(SOURCE)
    db.record_approval(SOURCE, TOPIC, 902)
    assert db.get_topic_by_id(TOPIC)["status"] == "queued"


@pytest.mark.parametrize("event", ["pending", "published", "unknown", "failed", "cancelled", "none", "later_cancel"])
def test_a_post_arriving_before_the_new_request_is_settled_blocks_both_claims(db, tmp_path, event):
    _first_panel(db, tmp_path)
    assert db.update_approval_decision(SOURCE, "regenerate", "operator")
    if event in ("pending", "cancelled", "later_cancel"):
        booking = db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [],
                                        status="cancelled" if event == "cancelled" else "pending")
    elif event != "none":
        db.record_publication(TOPIC, SOURCE, "upload-post", event, {})
    db.update_run(SOURCE, "regenerate")
    _ready_after_restart(db, False)
    with pytest.raises(ValueError, match="no longer ready"):
        db.create_run("fresh", TOPIC, check_queue=True)
    if event not in ("cancelled", "none"):
        with pytest.raises(ValueError, match="Posting"):
            _version(db, NEXT, SOURCE)
        assert not db.get_run(NEXT) and not db.get_setting(f"version-of:{NEXT}")
        if event != "later_cancel":
            return
        db.update_scheduled_post(booking, "cancelled")
        _ready_after_restart(db, False)
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    assert db.get_approval(SOURCE)["decision"] == "pending"


@pytest.mark.parametrize("event", ["requeue", "bump", "automatic", "pending", "later_failure", "unknown", "live",
                                   "also_booked", "other", "other_failed", "new_receipt", "positive"])
def test_only_a_requested_return_releases_a_failed_scheduled_reel(db, event):
    db.create_run(NEXT, TOPIC)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    db.update_run(NEXT, "scheduled")
    when = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    slot = db.add_scheduled_post(NEXT, "reel", when, [])
    assert db.claim_publication(NEXT, slot)
    detail = {"post_ids": {"facebook": "known"}} if event == "positive" else {}
    db.record_publication(TOPIC, NEXT, "upload-post", "failed", detail)
    db.update_run(NEXT, "failed")
    db.record_topic_status(TOPIC, "failed", NEXT)
    db.set_setting(recovery.POST_FAILED + NEXT, "1")
    state = {"pending": "pending", "unknown": "unknown", "live": "published"}.get(event, "failed")
    db.update_scheduled_post(slot, state)
    if event in ("other", "other_failed"):
        db.add_scheduled_post(NEXT, "carousel", when, [], status="failed" if event == "other_failed" else "pending")
    if event == "automatic":
        db.record_topic_status(TOPIC, "queued", NEXT)
    elif event == "bump":
        assert db.bump_topic(TOPIC)
    else:
        assert db.requeue_topic(TOPIC)
    if event == "later_failure":
        db.update_scheduled_post(slot, "failed", detail={"attempt": 2})
    if event == "also_booked":
        db.add_scheduled_post(NEXT, "reel", when, [])
    if event == "new_receipt":
        db.record_publication(TOPIC, NEXT, "upload-post", "failed", {})
    _ready_after_restart(db, event in ("requeue", "bump"))
    assert db.begin_resume(NEXT)


@pytest.mark.parametrize("route", ["failed", "bump", "answered"])
@pytest.mark.parametrize("later", ["none", "receipt", "retry_result", "marker", "same_slot", "new_slot", "other"])
def test_a_queue_return_only_covers_already_recorded_failures_even_in_one_clock_tick(
        db, monkeypatch, route, later):
    # Two successive transactions on Windows can have exactly the same UTC timestamp.
    tick = datetime.now(UTC).isoformat()
    monkeypatch.setattr("src.db._now", lambda: tick)
    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, "approved")
    assert db.claim_publication(NEXT)
    if route == "answered":
        db.record_publication(TOPIC, NEXT, "upload-post", "unknown", {})
        db.update_run(NEXT, "publish_unknown")
        assert db.settle_upload_answer(NEXT, False)["settled"]
    else:
        db.update_run(NEXT, "failed")
        db.record_topic_status(TOPIC, "failed", NEXT)
    receipt = db.record_publication(TOPIC, NEXT, "reel-retry", "failed", {})
    db.set_setting(recovery.POST_FAILED + NEXT, "1")
    slot = db.add_scheduled_post(NEXT, "reel", tick, [], status="failed")
    if route == "answered":
        assert db.choose_not_posted(NEXT, "requeued") is None
    elif route == "bump":
        assert db.bump_topic(TOPIC)
    else:
        assert db.requeue_topic(TOPIC)
    if later == "receipt":
        db.record_publication(TOPIC, NEXT, "upload-post", "failed", {})
    elif later == "retry_result":
        db.settle_receipt(receipt, "failed", {"retry": "retry1-facebook"})
    elif later == "marker":
        db.set_setting(recovery.POST_FAILED + NEXT, "1")
    elif later == "same_slot":
        assert db.update_scheduled_post(slot, "failed", expect="failed")
    elif later == "new_slot":
        db.add_scheduled_post(NEXT, "reel", tick, [], status="failed")
    elif later == "other":
        db.add_scheduled_post(NEXT, "fb_photo", tick, [], status="failed")
        db.record_publication(TOPIC, NEXT, "upload-post:fb_text", "failed", {})
        assert not db.update_scheduled_post(slot, "failed", expect="pending")
    _ready_after_restart(db, later in ("none", "other"))


@pytest.mark.parametrize("start", ["uncertain", "failed"])
@pytest.mark.parametrize("event", ["covered", "pair", "late", "wrong", "extra", "unknown_target", "other", "address",
                                   "positive", "published", "bad_limit", "old_reply", "future_failure"])
def test_a_negative_retry_answer_only_releases_its_own_receipts(db, start, event):
    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, "approved")
    assert db.claim_publication(NEXT)
    targets = ["facebook", "instagram"] if event == "pair" else ["facebook"]
    if start == "uncertain":
        db.record_publication(TOPIC, NEXT, "upload-post", "unknown", {"platforms": ["facebook"]})
        db.update_run(NEXT, "publish_unknown")
        assert db.settle_upload_answer(NEXT, False)["settled"]
        assert db.choose_not_posted(NEXT, "retrying", retry={"n": 1, "platforms": targets}) is None
    else:
        db.record_publication(TOPIC, NEXT, "upload-post", "failed", {"platforms": ["facebook"]})
        db.update_run(NEXT, "failed")
        db.record_topic_status(TOPIC, "failed", NEXT)
        db.set_setting(recovery.POST_FAILED + NEXT, "1")

    said = {"retry": "retry1-" + "-".join(targets), "platforms": targets}
    receipt = db.record_publication(TOPIC, NEXT, "reel-retry", "unknown", said)
    provider = {"platforms": ["facebook"], "ok": {}, "failed": {}}
    if event == "address":
        provider["post_urls"] = {"facebook": "an address"}
    if event == "positive":
        provider["ok"] = {"facebook": True}
    if event == "extra":
        provider["platforms"] = ["facebook", "instagram"]
    if event == "wrong":
        provider["platforms"] = ["instagram"]
    if event == "unknown_target":
        provider.pop("platforms")
    channel = "upload-post:carousel" if event == "other" else "upload-post"
    db.record_publication(TOPIC, NEXT, channel, "published" if event == "published" else "unknown", provider)
    if event == "pair":
        db.record_publication(TOPIC, NEXT, "instagram-graph", "unknown", {"platforms": ["instagram"]})
    db.settle_receipt(receipt, "unknown", said)
    assert db.answer_retry(NEXT, 1, False) is None
    if event in ("old_reply", "bad_limit"):
        db.settle_receipt(receipt, "failed", {**said, "not_posted_to": "invalid" if event == "bad_limit" else receipt})
    if start == "uncertain":
        assert db.choose_not_posted(NEXT, "requeued") is None
    else:
        assert db.requeue_topic(TOPIC)
    if event in ("late", "future_failure"):
        db.record_publication(TOPIC, NEXT, channel, "unknown" if event == "late" else "failed", provider)
    _ready_after_restart(db, event in ("covered", "pair"))


def test_a_deliberate_return_of_a_separate_published_episode_is_allowed(db):
    db.create_run("earlier", TOPIC)
    db.update_run("earlier", "published")
    db.record_publication(TOPIC, "earlier", "upload-post", "published", {})
    db.record_topic_status(TOPIC, "published", "earlier")
    assert db.requeue_topic(TOPIC)
    _ready_after_restart(db, True)


@pytest.mark.parametrize("kind", ["pending", "unknown", "cancelled", "scheduled", "published"])
def test_a_booking_arriving_after_retry_selection_blocks_the_late_version_claim(db, kind):
    db.create_run(SOURCE, TOPIC)
    db.update_run(SOURCE, "regenerate")
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed", error="stopped")
    db.record_topic_status(TOPIC, "failed", NEXT)
    now = datetime.now(UTC)
    recovery._keep(db, TOPIC, {"run": NEXT, "state": recovery.AGAIN, "cause": recovery.CRASH,
                               "due": now.isoformat(), "version": SOURCE})
    assert recovery.direct(db, now) == {"topic": TOPIC, "version": SOURCE}
    if kind in ("unknown", "published"):
        db.record_publication(TOPIC, NEXT, "facebook", kind, {})
    else:
        db.add_scheduled_post(NEXT, "reel", (now + timedelta(days=2)).isoformat(), [],
                              status="pending" if kind == "scheduled" else kind)
    if kind in ("scheduled", "published"):
        db.update_run(NEXT, kind)
        db.record_topic_status(TOPIC, kind, NEXT)
    if kind == "cancelled":
        _version(db, "third", SOURCE)
        assert db.get_run("third")["status"] == "producing"
    else:
        with pytest.raises(ValueError, match="Posting"):
            _version(db, "third", SOURCE)
        assert not db.get_run("third")
        assert not db.get_setting("version-of:third")
        assert db.get_topic_by_id(TOPIC)["last_run_id"] == NEXT


@pytest.mark.parametrize("late", ["pending", "unknown", "published", "cancelled", "fb_photo", "fb_text"])
@pytest.mark.parametrize("where", ["sibling", "ancestor"])
def test_late_activity_on_an_earlier_attempt_stays_with_the_replacement(db, original, tmp_path, late, where):
    from src import version_review

    _version(db, NEXT, SOURCE)
    if where == "sibling":
        db.update_run(NEXT, "failed")
        source, earlier = SOURCE, NEXT
    else:
        _master(db, tmp_path, NEXT)
        db.record_approval(NEXT, TOPIC, 901)
        source, earlier = NEXT, SOURCE
    assert db.update_approval_decision(source, "regenerate", "operator")
    db.update_run(source, "regenerate")
    _version(db, "third", source)
    if late in ("pending", "cancelled"):
        db.add_scheduled_post(earlier, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [], status=late)
    elif late.startswith("fb_"):
        db.record_publication(TOPIC, earlier, "upload-post:" + late, "published", {})
    else:
        db.record_publication(TOPIC, earlier, "facebook", late, {})
    blocked = late in ("pending", "unknown", "published")
    with db._conn() as conn:
        assert version_review.queue_posting(conn, "third") == blocked
        assert version_review.posting(conn, "third") == blocked
        if blocked:
            assert not version_review.return_topic(conn, TOPIC, "third", datetime.now(UTC).isoformat())
    if blocked:
        with pytest.raises(ValueError):
            db.record_approval("third", TOPIC, 903)
        assert not db.get_approval("third")
    db.update_run("third", "failed")
    assert bool(version_review.review_button(db, "third")) != blocked
    assert (db.get_run(source)["status"] == "pending_approval") != blocked
    if blocked:
        assert db.made_again(source) == earlier
        assert db.begin_resume("third") == version_review.POSTING
        assert db.get_run("third")["status"] == "failed"


@pytest.mark.parametrize("restored", [False, True])
@pytest.mark.parametrize("event", ["none", "pending", "unknown", "published", "cancelled", "stale", "auto", "photo"])
def test_explicit_remake_after_rejection_rechecks_the_choice_and_receipts(
        db, tmp_path, monkeypatch, restored, event):
    import main
    from src import version_review

    _first_panel(db, tmp_path)
    if restored:
        assert db.update_approval_decision(SOURCE, "regenerate", "operator")
        db.update_run(SOURCE, "regenerate")
        _version(db, NEXT, SOURCE)
        db.update_run(NEXT, "failed")
    assert db.update_approval_decision(SOURCE, "rejected", "operator")
    db.update_run(SOURCE, "rejected")
    db.record_topic_status(TOPIC, "rejected", SOURCE)
    before = db.get_approval(SOURCE)
    (tmp_path / SOURCE).mkdir(exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "new_version_short", lambda *a: "")
    monkeypatch.setattr(main, "research_wait_words", lambda *a: "")
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    assert not coord.rerender_refusal(SOURCE)
    offered = coord.remake_args(SOURCE)
    if event in ("pending", "cancelled"):
        db.add_scheduled_post(SOURCE, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [], status=event)
    elif event in ("published", "unknown", "photo"):
        db.record_publication(TOPIC, SOURCE, "upload-post:fb_photo" if event == "photo" else "instagram",
                              "published" if event == "photo" else event, {})
    options = {}
    if "--rejected-revision" in offered and event != "auto":
        rev = int(offered[offered.index("--rejected-revision") + 1])
        assert rev == before["revision"]
        options["rejected_revision"] = rev + int(event == "stale")
        if "--rejected-after" in offered:
            options["rejected_after"] = offered[offered.index("--rejected-after") + 1]
    if event in ("pending", "unknown", "published", "stale", "auto"):
        with pytest.raises(ValueError):
            db.create_run("fresh", TOPIC, settings={"version-of:fresh": SOURCE}, **options)
        assert not db.get_run("fresh") and not db.get_setting("version-of:fresh")
        if event not in ("stale", "auto"):
            assert coord.rerender_refusal(SOURCE) == version_review.POSTING
    else:
        db.create_run("fresh", TOPIC, settings={"version-of:fresh": SOURCE}, **options)
        assert db.get_run("fresh")["status"] == "producing"
        db.update_run("fresh", "failed")
        assert not db.waiting_reviews()
    assert db.get_approval(SOURCE) == before
    assert not db.claim_publication(SOURCE)


def _rejected_args(args):
    return {option[2:].replace("-", "_"): int(value) if option == "--rejected-revision" else value
            for option, value in zip(args[::2], args[1::2], strict=True) if option.startswith("--rejected-")}


@pytest.mark.parametrize("restored", [False, True])
@pytest.mark.parametrize("state", ["producing", "pending_approval", "approved", "rejected", "failed", "timed_out",
                                   "waiting_research", "cancelled"])
def test_repeat_make_again_only_a_fresh_choice_after_a_stopped_run(db, tmp_path, monkeypatch, restored, state):
    import main

    _first_panel(db, tmp_path)
    if restored:
        assert db.update_approval_decision(SOURCE, "regenerate", "operator")
        db.update_run(SOURCE, "regenerate")
        _version(db, NEXT, SOURCE)
        db.update_run(NEXT, "failed")
    assert db.update_approval_decision(SOURCE, "rejected", "operator")
    db.update_run(SOURCE, "rejected")
    db.record_topic_status(TOPIC, "rejected", SOURCE)
    (tmp_path / SOURCE).mkdir(exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "new_version_short", lambda *a: "")
    monkeypatch.setattr(main, "research_wait_words", lambda *a: "")
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    assert not coord.rerender_refusal(SOURCE)
    args = coord.remake_args(SOURCE)

    def make(run, order):
        db.create_run(run, TOPIC, settings={"version-of:" + run: SOURCE}, **_rejected_args(order))

    make("d", args)
    if state in ("pending_approval", "approved", "rejected"):
        _master(db, tmp_path, "d")
        db.record_approval("d", TOPIC, 990)
        if state != "pending_approval":
            assert db.update_approval_decision("d", state, "operator")
    db.update_run("d", state)
    if state in ("producing", "pending_approval", "approved", "rejected"):
        assert coord.rerender_refusal(SOURCE)
        with pytest.raises(ValueError):
            make("offered", coord.remake_args(SOURCE))
    else:
        assert not coord.rerender_refusal(SOURCE)
    with pytest.raises(ValueError):
        make("stale", args)
    assert not db.get_run("stale") and not db.get_setting("version-of:stale")
    if state in ("failed", "timed_out", "waiting_research", "cancelled"):
        fresh = coord.remake_args(SOURCE)
        assert fresh != args
        make("e", fresh)
        assert db.get_run("e")["status"] == "producing"
    assert db.get_approval(SOURCE)["decision"] == "rejected"


@pytest.mark.parametrize("state", ["pending", "unknown", "published", "cancelled", "fb_photo", "none"])
def test_rejected_return_checks_the_last_booking_at_queue_claim(db, tmp_path, state):
    _first_panel(db, tmp_path)
    assert db.update_approval_decision(SOURCE, "rejected", "operator")
    db.update_run(SOURCE, "rejected")
    db.record_topic_status(TOPIC, "rejected", SOURCE)
    assert db.requeue_topic(TOPIC)
    if state in ("pending", "cancelled", "fb_photo"):
        db.add_scheduled_post(SOURCE, "fb_photo" if state == "fb_photo" else "reel",
                              datetime.now(UTC).isoformat(), [], status="pending" if state == "fb_photo" else state)
    elif state != "none":
        db.record_publication(TOPIC, SOURCE, "facebook", state, {})
    if state in ("pending", "unknown", "published"):
        with pytest.raises(ValueError):
            db.create_run("fresh", TOPIC, check_queue=True)
        assert not db.get_run("fresh")
    else:
        db.create_run("fresh", TOPIC, check_queue=True)
        assert db.get_run("fresh")["status"] == "producing"


@pytest.mark.parametrize(("kind", "status"), [("carousel", "pending"), ("carousel", "waiting"),
                                               ("carousel", "blocked"), ("tiktok", "pending"),
                                               ("reel", "pending"), ("reel", "blocked")])
def test_a_previous_distinct_episode_keeps_its_own_followers_and_slot_order(db, kind, status):
    db.create_run(SOURCE, TOPIC)
    db.update_run(SOURCE, "scheduled" if kind == "reel" else "published")
    if kind != "reel":
        db.record_publication(TOPIC, SOURCE, "facebook", "published", {})
    due = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    db.add_scheduled_post(SOURCE, kind, due, [], status=status)
    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, "scheduled")
    booking = db.add_scheduled_post(NEXT, "reel", due, [])
    if kind == "reel":
        assert db.made_again(SOURCE, posting=True) == NEXT
        assert db.made_again(NEXT) == SOURCE
    else:
        assert not db.made_again(NEXT)
    assert not db.made_again(NEXT, posting=True)
    assert db.claim_publication(NEXT, booking=booking, due=due)


@pytest.mark.parametrize("evidence", ["unknown", "published", "pending", "none", "cancelled", "fb_photo"])
def test_receipt_in_same_clock_tick_as_recovered_review_is_checked_again_at_claim(db, original, evidence):
    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, "failed")
    assert db.update_approval_decision(SOURCE, "approved", "operator")
    db.update_run(SOURCE, "approved")
    assert not db.made_again(SOURCE)
    stamp = db.get_run(SOURCE)["created_at"]
    if evidence in ("unknown", "published", "fb_photo"):
        db.record_publication(TOPIC, NEXT, "upload-post:fb_photo" if evidence == "fb_photo" else "facebook",
                              "published" if evidence == "fb_photo" else evidence, {})
        with db._conn() as conn:
            conn.execute("UPDATE publications SET created_at=? WHERE run_id=?", (stamp, NEXT))
    elif evidence != "none":
        db.add_scheduled_post(NEXT, "reel", stamp, [], status=evidence)
    conflict = evidence in ("unknown", "published", "pending")
    assert db.made_again(SOURCE) == (NEXT if conflict else None)
    assert db.claim_publication(SOURCE) != conflict


def test_a_later_booking_still_blocks_restoration_if_its_run_is_marked_failed(db, original):
    _version(db, NEXT, SOURCE)
    db.create_run("sibling", TOPIC)
    db.add_scheduled_post("sibling", "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    db.update_run(NEXT, "failed")
    db.update_run("sibling", "failed")
    db.update_run(NEXT, "failed")
    assert not db.waiting_reviews()


@pytest.mark.parametrize("action", ["approve", "reject", "regenerate"])
@pytest.mark.parametrize("seen", ["earlier", "reset", "none"])
def test_a_command_cannot_decide_a_new_cut_arriving_after_the_read(db, monkeypatch, action, seen):
    from types import SimpleNamespace

    import main
    from src import telegram_bot

    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, "pending_approval")
    if seen != "none":
        db.record_approval(NEXT, TOPIC, 667)
    if seen == "reset":
        db.reset_approval(NEXT)
    monkeypatch.setattr(main, "PipelineDatabase", lambda *a, **kw: db)
    monkeypatch.setattr(main, "gate_problems", lambda *a: [])
    monkeypatch.setattr(main, "cli_review_problem", lambda *a: None)
    monkeypatch.setattr(main, "new_version_short", lambda *a: "")
    monkeypatch.setattr(main, "regeneration_limit_reached", lambda *a: False)
    closed = []
    monkeypatch.setattr(telegram_bot, "TelegramApprovalBot",
                        lambda **kw: SimpleNamespace(dismiss_approval_buttons=closed.append))
    read = db.get_approval
    history = []

    def fresh(run):
        observed = read(run)
        if not history:
            history.append(observed)
            db.record_approval(NEXT, TOPIC, 668)
        return observed

    monkeypatch.setattr(db, "get_approval", fresh)
    main.main(["review", action, NEXT])
    latest = read(NEXT) or {}
    assert history and latest["telegram_message_id"] == 668
    assert latest["decision"] == "pending" and not latest["decided_by"]
    assert not closed


@pytest.mark.parametrize("state", ["producing", "publishing"])
@pytest.mark.parametrize("takeover", ["worker", "same attempt newer state", "claim released", "new progress"])
def test_a_supervisor_snapshot_cannot_stop_another_attempt(db, original, monkeypatch, tmp_path, state, takeover):
    import json

    from src import config, worker_deadline as wd

    _version(db, NEXT, SOURCE)
    db.update_run(NEXT, state)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    owner = wd.OWNER_PREFIX + NEXT
    db.set_setting(owner, json.dumps({"attempt": "old", "pid": 771}))
    original_scan = wd.owned_runs
    progress = json.dumps({"run_id": NEXT, "owner_pid": 842})

    def during_scan(database, attempt):
        known = original_scan(database, attempt)
        assert len(known) == 1
        if takeover == "worker":
            database.set_setting(owner, json.dumps({"attempt": "new", "pid": 842}))
        elif takeover == "claim released":
            database.set_setting(owner, "")
        elif takeover == "same attempt newer state":
            with database._conn() as conn:
                conn.execute("UPDATE runs SET updated_at='2024-01-02T00:00:00Z' WHERE run_id=?", (NEXT,))
        if takeover != "same attempt newer state":
            database.set_setting("active_progress", progress)
        database.set_setting(wd.STARTED_PREFIX + NEXT, "new clock")
        return known

    monkeypatch.setattr(wd, "owned_runs", during_scan)
    notes = []
    assert not wd.finalize_stopped_worker(db, "old", lambda *a, **kw: notes.append(a), 90, 5)
    assert not notes and db.get_run(NEXT)["status"] == state
    assert (db.get_topic_by_id(TOPIC) or {})["status"] == "in_production"
    if takeover != "same attempt newer state":
        assert db.get_setting("active_progress") == progress
    assert db.get_setting(wd.STARTED_PREFIX + NEXT) == "new clock"
    assert db.get_approval(SOURCE)["decision"] == "regenerate"


def test_supervisor_cleanup_is_complete_before_a_new_worker_can_take_over(db, original, monkeypatch, tmp_path):
    import json

    from src import config, worker_deadline as wd
    from src.publication_lock import exclusive

    _version(db, NEXT, SOURCE)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    owner = wd.OWNER_PREFIX + NEXT
    db.set_setting(owner, json.dumps({"attempt": "old", "pid": 771}))
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "message_id": 75}))
    db.set_setting(wd.STARTED_PREFIX + NEXT, "prior")
    newer = json.dumps({"run_id": NEXT, "owner_pid": 832})
    events = []

    def finish(*args, **kwargs):
        with exclusive(db.db_path, "topic-images:" + TOPIC) as free:
            events.append((free, db.get_setting("active_progress"), db.get_setting(wd.STARTED_PREFIX + NEXT)))
        db.update_run(NEXT, "producing")
        db.set_setting(owner, json.dumps({"attempt": "new", "pid": 832}))
        db.set_setting("active_progress", newer)
        db.record_topic_status(TOPIC, "in_production", NEXT)
        db.set_setting(wd.STARTED_PREFIX + NEXT, "after")
        db.set_setting(wd.NOTICE_PREFIX + NEXT, "later notice")

    assert wd.finalize_stopped_worker(db, "old", lambda *a, **kw: None, 90, 5, finish) == [NEXT]
    assert events == [(False, None, None)]
    assert db.get_run(NEXT)["status"] == "producing"
    assert (db.get_topic_by_id(TOPIC) or {})["status"] == "in_production"
    assert db.get_setting("active_progress") == newer
    assert db.get_setting(wd.STARTED_PREFIX + NEXT) == "after"
    assert db.get_setting(wd.NOTICE_PREFIX + NEXT) == "later notice"


@pytest.mark.parametrize("state, final", [("producing", "timed_out"), ("publishing", "publish_unknown")])
def test_a_busy_topic_does_not_lose_the_supervisors_only_stop(db, state, final, tmp_path, monkeypatch):
    import json

    from src import config, worker_deadline as wd
    from src.publication_lock import exclusive

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    db.create_run(NEXT, TOPIC)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    db.update_run(NEXT, state)
    db.set_setting(wd.OWNER_PREFIX + NEXT, json.dumps({"attempt": "stopped", "pid": 720}))
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "message_id": 42, "owner_pid": 720}))
    db.set_setting(wd.STARTED_PREFIX + NEXT, "old clock")
    notes, cards = [], []
    with exclusive(db.db_path, "topic-images:" + TOPIC) as held:
        assert held
        changed = wd.finalize_stopped_worker(db, "stopped", lambda *a, **kw: notes.append(kw), 60, 3,
                                             lambda *a, **kw: cards.append(a))
        assert changed == [NEXT]
        assert db.get_run(NEXT)["status"] == final
        assert len(notes) == 1
    assert not cards  # finishing the card may clear the next worker's progress
    assert not db.get_setting("active_progress") and not db.get_setting(wd.STARTED_PREFIX + NEXT)
    assert (db.get_topic_by_id(TOPIC) or {})["status"] == ("queued" if state == "producing" else final)
    assert not wd.finalize_stopped_worker(db, "stopped", lambda *a, **kw: notes.append(kw), 60, 3)
    assert len(notes) == 1


@pytest.mark.parametrize("commitment", ["booking", "published", "unknown", "cancelled", "expired", "none"])
@pytest.mark.parametrize("cut", ["failed", "timed_out"])
def test_a_stopped_topic_with_a_commitment_remains_held_after_the_stale_threshold(db, commitment, cut):
    from src.db import PipelineDatabase, STALE_PRODUCTION_HOURS

    db.create_run(NEXT, TOPIC)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    if commitment in ("booking", "expired", "cancelled"):
        db.add_scheduled_post(NEXT, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [],
                              status="pending" if commitment == "booking" else commitment)
    if commitment in ("published", "unknown"):
        db.record_publication(TOPIC, NEXT, "facebook", commitment, {})
    db.update_run(NEXT, cut)
    then = datetime.now(UTC) - timedelta(hours=STALE_PRODUCTION_HOURS + 1)
    with db._conn() as conn:
        conn.execute("UPDATE topics SET updated_at=? WHERE id=?", (then.isoformat(), TOPIC))
    reopened = PipelineDatabase(db.db_path)
    protected = commitment in ("booking", "published", "unknown")
    assert (TOPIC in reopened.topic_holds()) == protected
    assert (TOPIC not in {t["id"] for t in reopened.ranked_topics()}) == protected
    if protected:
        assert "Posting" in reopened.topic_holds(lasting=True)[TOPIC]


def test_an_idle_manual_sweep_retries_interrupted_work_after_a_busy_restart(db, tmp_path, monkeypatch):
    from types import SimpleNamespace

    import main
    from src import config
    from src.publication_lock import exclusive
    from src.topic_engine import TopicEngine

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    db.create_run(NEXT, TOPIC)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    coordinator = SimpleNamespace(db=db, topic_engine=TopicEngine(db))
    with exclusive(db.db_path, "topic-images:" + TOPIC) as held:
        assert held and not main.reconcile_interrupted_runs(db, coordinator.topic_engine)
    notified = []
    bot = SimpleNamespace(notify=lambda text, **kw: notified.append(text))
    seen = []
    monkeypatch.setattr(main, "resume_reviews", lambda *a, **kw: seen.append(kw))
    for _ in range(2):
        main._manual_review_sweep(coordinator, bot, None, set())
    assert db.get_run(NEXT)["status"] == "failed"
    assert len(notified) == 1 and seen == [{"decided_only": True}] * 2


@pytest.mark.parametrize("commitment", ["booking", "published", "unknown"])
@pytest.mark.parametrize("stop", ["startup", "deadline", "stage"])
def test_an_interrupted_run_with_a_booking_or_receipt_cannot_go_back_in_the_queue(
        db, tmp_path, monkeypatch, commitment, stop):
    import json

    import main
    from src import config, worker_deadline as wd
    from src.topic_engine import TopicEngine

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    db.create_run(NEXT, TOPIC)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    if commitment == "booking":
        db.add_scheduled_post(NEXT, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [])
    else:
        db.record_publication(TOPIC, NEXT, "facebook", commitment, {})
    if stop == "startup":
        monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
        assert main.reconcile_interrupted_runs(db, TopicEngine(db)) == [NEXT]
    elif stop == "deadline":
        db.set_setting(wd.OWNER_PREFIX + NEXT, json.dumps({"attempt": "old"}))
        assert wd.finalize_stopped_worker(db, "old", lambda *a, **kw: None, 60, 3) == [NEXT]
    else:
        db.update_run(NEXT, "timed_out")
        assert not wd.requeue_topic(db, db.get_run(NEXT))
    assert (db.get_topic_by_id(TOPIC) or {})["status"] != "queued"


@pytest.mark.parametrize("state", ["producing", "publishing"])
def test_a_fresh_claim_retires_only_the_previous_attempts_progress_and_notice(
        db, tmp_path, monkeypatch, state):
    import json
    import os

    import main
    from src import config, worker_deadline as wd

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    db.create_run(NEXT, TOPIC)
    db.update_run(NEXT, state)
    db.record_topic_status(TOPIC, "in_production", NEXT)
    db.set_setting(wd.OWNER_PREFIX + NEXT, json.dumps({"attempt": "old", "pid": os.getpid() + 1}))
    db.set_setting(wd.NOTICE_PREFIX + NEXT, "a prior run already sent its notice")
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "owner_pid": os.getpid() + 1,
                                                 "owner_identity": "previous", "message_id": 73}))
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "fresh")
    main.claim_run(db, NEXT)
    assert not db.get_setting("active_progress")
    if state == "producing":
        db.set_active_progress(NEXT, "Testing", 1, 5, "Starting")
        assert (db.get_active_progress() or {})["owner_pid"] == os.getpid()
    else:
        # An upload no longer has a render progress card. Its owner still needs a posting decision.
        assert db.get_active_progress() is None
    records = []
    assert wd.finalize_stopped_worker(db, "fresh", lambda *a, **kw: records.append(kw), 60, 3) == [NEXT]
    assert len(records) == 1
    if state == "publishing":
        assert "pubok:" in str(records) and "pubno:" in str(records)
    assert not wd.finalize_stopped_worker(db, "fresh", lambda *a, **kw: records.append(kw), 60, 3)
    assert len(records) == 1


def test_the_current_attempt_keeps_its_notice_and_ignores_a_late_release(db, monkeypatch):
    import json

    import main
    from src import config, worker_deadline as wd

    db.create_run(NEXT, TOPIC)
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "fresh")
    main.claim_run(db, NEXT)
    db.set_setting(wd.NOTICE_PREFIX + NEXT, "sent")
    main.claim_run(db, NEXT)
    assert db.get_setting(wd.NOTICE_PREFIX + NEXT) == "sent"
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "earlier")
    main.release_run(db, NEXT)
    assert json.loads(db.get_setting(wd.OWNER_PREFIX + NEXT))["attempt"] == "fresh"
    assert db.get_setting(wd.STARTED_PREFIX + NEXT)
    assert db.get_setting(wd.NOTICE_PREFIX + NEXT) == "sent"


def test_new_progress_and_deadline_after_interruption_cannot_be_removed_by_old_cleanup(
        db, original, monkeypatch):
    import json

    import main
    from src import process_state, version_review, worker_deadline

    _version(db, NEXT, SOURCE)
    db.set_setting("active_progress", json.dumps({"run_id": NEXT, "owner_pid": 41}))
    monkeypatch.setattr(process_state, "identity", lambda *args: None)
    original_check = version_review.interrupted
    deadline = worker_deadline.STARTED_PREFIX + NEXT
    statuses = []

    def start_again(*args, **kwargs):
        result = original_check(*args, **kwargs)
        assert result
        db.update_run(NEXT, "producing")
        db.set_setting(main.RUN_OWNER_PREFIX + NEXT, json.dumps({"pid": 724}))
        db.set_setting("active_progress", json.dumps({"run_id": NEXT, "owner_pid": 724}))
        db.set_setting(deadline, "started again")
        return result

    from types import SimpleNamespace

    monkeypatch.setattr(version_review, "interrupted", start_again)
    engine = SimpleNamespace(record_status=lambda *a, **kw: statuses.append(a))
    main.reconcile_interrupted_runs(db, engine)
    assert not statuses and db.get_run(NEXT)["status"] == "producing"
    assert db.get_setting(deadline) == "started again"
    assert json.loads(db.get_setting("active_progress"))["owner_pid"] == 724


@pytest.mark.parametrize("decision", ["approved", "rejected", "regenerate"])
def test_a_previous_approval_cannot_be_reused_between_attempts(db, tmp_path, decision):
    db.create_run(NEXT, TOPIC)
    _master(db, tmp_path, NEXT)
    revision = db.record_approval(NEXT, TOPIC, 111)
    assert db.update_approval_decision(NEXT, "approved", "cli")
    db.update_run(NEXT, "failed")
    db.reset_approval(NEXT)
    db.update_run(NEXT, "producing")
    assert not db.list_pending_approvals() and not db.waiting_reviews()
    assert not db.update_approval_decision(NEXT, decision, "cli")
    _master(db, tmp_path, NEXT, b"new master")
    assert not db.update_approval_decision(NEXT, decision, "cli")
    assert not db.claim_publication(NEXT)
    current = db.record_approval(NEXT, TOPIC, 112, only_pending=True)
    assert current > revision and db.get_approval(NEXT)["decision"] == "pending"
    assert db.update_approval_decision(NEXT, decision, "cli")
    assert db.get_approval(NEXT)["decision"] == decision
