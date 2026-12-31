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
