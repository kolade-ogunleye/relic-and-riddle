"""Future Reel replacements protect the old booking until an approved successor can take its place."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import notifications, posting_view, rehearsal

TOPIC = "01_topic"
OLD = "old_video"
NEW = "new_video"


@pytest.fixture
def booked(db, tmp_path, monkeypatch):
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, False
    monkeypatch.setattr(c, "topic_engine", SimpleNamespace(record_status=db.record_topic_status), raising=False)
    bot = SimpleNamespace(stamp_review_outcome=lambda *a, **k: True)
    monkeypatch.setattr(c, "telegram_bot", bot, raising=False)
    monkeypatch.setattr(c, "_alert", lambda *a, **kw: None)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "research_wait_words", lambda *a, **k: "")
    monkeypatch.setattr(main, "new_version_short", lambda *a: "")
    monkeypatch.setattr(rehearsal, "would_not_post", lambda *a: "")
    monkeypatch.setattr(c, "_require_release", lambda *a, **kw: None)
    db.create_run(OLD, TOPIC)
    folder = tmp_path / OLD
    folder.mkdir()
    video = folder / "master.mp4"
    video.write_bytes(b"prior Reel")
    db.update_run(OLD, "pending_approval", master_video_path=video, script_payload={"caption": "Original"})
    db.record_approval(OLD, TOPIC)
    assert db.update_approval_decision(OLD, "approved", "tester")
    db.update_run(OLD, "scheduled")
    db.record_topic_status(TOPIC, "scheduled", OLD)
    due = datetime.now(UTC).replace(microsecond=0) + timedelta(days=3)
    reel = db.add_scheduled_post(OLD, "reel", due.isoformat(), [])
    slides = db.add_scheduled_post(OLD, "carousel", None, ["old-slide.png"], status="waiting")
    return SimpleNamespace(c=c, db=db, due=due, reel=reel, slides=slides, root=tmp_path)


def _start(b, run=NEW):
    assert b.c.prepare_new_version(OLD) is None
    b.db.create_run(run, TOPIC, settings={f"version-of:{run}": OLD, f"run_mode:{run}": "live"})


def _slots(db):
    return [(p["id"], p["kind"], p["due_at"]) for p in db.list_scheduled_posts()]


@pytest.mark.parametrize("at", ["old_button", "before_tap", "dispatch", "cancel", "changed_problem",
                                "moved", "declined", "replay", "rollback"])
def test_a_blocked_appointment_cannot_turn_into_a_different_order(booked, monkeypatch, at):
    import json
    from src import booked_version, control

    b = booked
    monkeypatch.setattr(rehearsal, "would_not_post",
                        lambda db, pid: rehearsal._found(db, pid).get("problem", ""))
    key = str(b.db.run_key(OLD))
    record = rehearsal.FOUND + str(b.reel)
    b.db.set_setting(record, json.dumps({"problem": "Fact check failed"}))
    before = _slots(b.db)
    starts = []
    actions = []

    def request(source, accepted=None):
        actions.append(accepted)
        if at == "dispatch":
            b.db.set_setting(record, "")
        return main.new_version(b.c, source, lambda run: starts.append(run) or "Started", expected=accepted)

    handle = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"newversion": request})
    question, buttons = handle("newversion" if at == "old_button" else "newversionask", key)
    assert "bookings are cancelled" in question and not starts and not actions
    yes = buttons[0][0]["callback_data"]
    if at == "old_button":
        assert yes.startswith(f"newversion:{key}:")
    elif at == "before_tap":
        b.db.set_setting(record, "")
    elif at == "changed_problem":
        b.db.set_setting(record, json.dumps({"problem": "Different rehearsal"}))
    elif at == "moved":
        with b.db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id=?",
                         ((b.due + timedelta(hours=1)).isoformat(), b.reel))
        before = _slots(b.db)
    elif at == "cancel":
        cancel = b.db.cancel_reel_bookings

        def corrected(*args, **kwargs):
            b.db.set_setting(record, "")
            return cancel(*args, **kwargs)

        monkeypatch.setattr(b.db, "cancel_reel_bookings", corrected)
    elif at == "declined":
        no = next(btn["callback_data"] for row in buttons for btn in row if "Not now" in btn["text"])
        handle(*no.split(":", 1))
    elif at == "rollback":
        def stop(*args):
            raise RuntimeError("interrupted")
        monkeypatch.setattr(booked_version, "send_back", stop)
        with pytest.raises(RuntimeError, match="interrupted"):
            handle(*yes.split(":", 1))

    if at not in ("old_button", "rollback"):
        handle(*yes.split(":", 1))
        handle(*yes.split(":", 1))
    if at == "replay":
        assert starts == [OLD] and len(actions) == 1 and actions[0] is not None
        assert len(b.db.list_scheduled_posts(("cancelled",))) == 2
        assert b.db.get_run(OLD)["status"] == "regenerate"
        assert json.loads(b.db.get_setting(f"decision_reason:{OLD}"))["reason"] == "facts"
    else:
        assert not starts and _slots(b.db) == before
        assert not b.db.list_scheduled_posts(("cancelled",))
        assert b.db.get_run(OLD)["status"] == "scheduled"
        assert not b.db.get_setting(f"decision_reason:{OLD}")
    assert not booked_version.paused(b.db, OLD)


def test_a_healthy_booking_can_request_a_replacement_and_failure_keeps_both_slots(booked):
    b = booked
    before = _slots(b.db)
    _start(b)
    assert not b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())
    b.db.update_run(NEW, "failed")
    assert b.db.get_run(OLD)["status"] == "scheduled" and _slots(b.db) == before
    assert all(post["run_id"] == OLD for post in b.db.list_scheduled_posts())
    assert not b.db.list_scheduled_posts(("cancelled",))


@pytest.mark.parametrize("change", ["none", "receipt", "time", "unknown", "decision", "sibling"])
def test_the_real_release_gate_recognises_only_the_childs_reserved_appointments(booked, monkeypatch, change):
    from src import release

    b = booked
    _start(b)
    _new_cut(b)
    with b.db._conn() as conn:
        if change == "receipt":
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, created_at) "
                         "VALUES (?,?,?,?,?)",
                         (TOPIC, OLD, "coordinator", "unknown", datetime.now(UTC).isoformat()))
        elif change == "time":
            conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id=?",
                         ((b.due + timedelta(hours=1)).isoformat(), b.reel))
        elif change == "decision":
            conn.execute("UPDATE approvals SET revision=revision+1 WHERE run_id=?", (OLD,))
    if change == "unknown":
        b.db.add_scheduled_post(OLD, "other", b.due.isoformat(), [])
    if change == "sibling":
        b.db.create_run("sibling", TOPIC)
        b.db.update_run("sibling", "failed")
        b.db.add_scheduled_post("sibling", "reel", b.due.isoformat(), [])
    # Keep the real review binding, duplicate gate and schedule transfer. No provider or encoder.
    monkeypatch.delattr(b.c, "_require_release")
    monkeypatch.setattr(b.c, "_recheck_facts", lambda *a, **k: None)
    monkeypatch.setattr(b.c, "_need_second_check", lambda *a: None)
    monkeypatch.setattr(release, "require_release", lambda *a, **k: {})
    assert not b.db.claim_publication(OLD, booking=b.reel)
    assert not b.db.claim_publication(NEW)
    if change == "none":
        assert b.db.made_again(NEW) is None and b.db.made_again(NEW, video=True) is None
        assert b.db.made_again(NEW, posting=True) == OLD
        assert b.c.schedule_run(NEW)["scheduled_for"] == b.due.isoformat()
        assert b.db.booking_open(b.reel, owner=NEW)
    else:
        assert b.db.made_again(NEW) and b.db.made_again(NEW, video=True)
        with pytest.raises(release.ReleaseBlocked, match="made again"):
            b.c._require_release(b.db.get_run(NEW), posting=False)
        assert all(p["run_id"] != NEW for p in b.db.list_scheduled_posts())


@pytest.mark.parametrize("event", ["capture", "restart", "delivered", "late"])
def test_a_reserved_review_survives_only_after_delivery(booked, monkeypatch, event):
    from src import booked_version, version_review

    b = booked
    _start(b)
    _new_cut(b, decision=None)
    revision = b.db.get_approval(NEW)["revision"]
    delivered = event in ("delivered", "late")
    if delivered:
        with b.db._conn() as conn:
            version_review.delivered(conn, NEW, datetime.now(UTC).isoformat())
    if event in ("capture", "late"):
        version_review.undelivered(b.db, NEW, revision)
    else:
        monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
        main.reconcile_interrupted_runs(b.db)
    if delivered:
        assert booked_version.paused(b.db, OLD)
        assert b.db.get_run(NEW)["status"] == "pending_approval"
        assert [r[0] for r in b.db.waiting_reviews()] == [NEW]
    else:
        assert b.db.booking_open(b.reel, owner=OLD)
        assert b.db.get_run(NEW)["status"] == "failed"
        assert not b.db.waiting_reviews() and not b.db.older_reviews()
        assert not b.db.update_approval_decision(NEW, "approved", "cli")
        assert booked_version.offer(b.db, OLD)


@pytest.mark.parametrize("event", ["first", "late", "resend", "stale"])
def test_a_failed_resend_keeps_the_booking_and_only_offers_the_current_review(booked, monkeypatch, event):
    from src import booked_version, telegram_bot, version_review

    b = booked
    _start(b)
    _new_cut(b, decision=None)
    bot = telegram_bot.TelegramApprovalBot(db=b.db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    sent = []
    monkeypatch.setattr(notifications, "say", lambda send, text, **kw: sent.append(kw))
    monkeypatch.setattr(notifications, "has_open", lambda db, key: any(n["key"] == key for n in sent))
    revision = b.db.get_approval(NEW)["revision"]
    if event != "first":
        with b.db._conn() as conn:
            version_review.delivered(conn, NEW, datetime.now(UTC).isoformat())
        if event in {"resend", "stale"}:
            latest = b.db.record_approval(NEW, TOPIC, only_pending=True)
            assert latest > revision
            if event == "resend":
                revision = latest
    bot._review_undelivered(NEW, "capture error", revision=revision)
    assert booked_version.paused(b.db, OLD) == (event != "first")
    assert bot.review_undelivered(NEW) == (event == "resend")
    if event == "resend":
        assert sent[0]["buttons"][0]["callback_data"] == f"resend:{b.db.run_key(NEW)}"
    elif event == "first":
        assert sent[0]["actions"][0]["callback_data"] == f"cpost:{b.db.run_key(OLD)}"
    else:
        assert not sent


@pytest.mark.parametrize("resolved", ["crash", "notified", "delivered"])
def test_an_interrupted_resend_never_waits_on_the_previous_card(booked, monkeypatch, resolved):
    from src import booked_version, version_review

    b = booked
    _start(b)
    _new_cut(b, decision=None)
    rev = b.db.get_approval(NEW)["revision"]
    with b.db._conn() as conn:
        version_review.delivered(conn, NEW, datetime.now(UTC).isoformat())
    assert b.db.record_approval(NEW, TOPIC, only_pending=True) > rev
    assert not b.db.waiting_reviews()
    if resolved == "notified":
        notifications.post(b.db, notifications.NEEDS, f"undelivered:{NEW}", "Review not ready", run=NEW,
                           actions=[{"text": "Open it again", "callback_data": f"resend:{b.db.run_key(NEW)}"}])
    elif resolved == "delivered":
        with b.db._conn() as conn:
            version_review.delivered(conn, NEW, datetime.now(UTC).isoformat())
    monkeypatch.setattr(main, "INTERRUPTED_GRACE_SECONDS", 0)
    main.reconcile_interrupted_runs(b.db)
    assert not b.db.update_approval_decision(NEW, "approved", "telegram", revision=rev)
    assert bool(b.db.waiting_reviews()) == (resolved == "delivered")
    if resolved == "crash":
        assert b.db.booking_open(b.reel, owner=OLD) and b.db.get_run(NEW)["status"] == "failed"
    else:
        assert booked_version.paused(b.db, OLD) and b.db.get_run(NEW)["status"] == "pending_approval"


def test_stopping_a_reserved_worker_returns_the_booking_without_reopening_a_review(booked, monkeypatch):
    import json

    from src import booked_version, stage_timer, version_review, worker_deadline

    b = booked
    before, decision = _slots(b.db), b.db.get_approval(OLD)
    _start(b)
    b.db.record_topic_status(TOPIC, "in_production", NEW)
    b.db.set_setting(worker_deadline.OWNER_PREFIX + NEW, json.dumps({"attempt": "active"}))
    monkeypatch.setattr(stage_timer, "file_findings", lambda *a: None)
    notices = []
    monkeypatch.setattr(notifications, "say", lambda sender, text, **kw: notices.append((text, kw["actions"])))
    assert worker_deadline.finalize_stopped_worker(b.db, "older", lambda *a: None, 45, 3) == []
    assert booked_version.paused(b.db, OLD)
    assert worker_deadline.finalize_stopped_worker(b.db, "active", lambda *a: None, 45, 3) == [NEW]
    assert b.db.get_approval(OLD) == decision and b.db.get_run(OLD)["status"] == "scheduled"
    assert _slots(b.db) == before and b.db.booking_open(b.reel, owner=OLD)
    assert not version_review.review_button(b.db, NEW)
    (text, actions), = notices
    assert "Posting" in text and "Re-render" not in text and "made again" not in text
    assert [item["callback_data"] for item in actions] == [f"cpost:{b.db.run_key(OLD)}", f"chist:{b.db.run_key(NEW)}"]
    from src.control import history_details
    history, buttons = history_details(b.db, b.db.run_key(NEW))
    assert "Posting" in history and "Re-render" not in history
    assert buttons[0][0]["callback_data"] == f"cpost:{b.db.run_key(OLD)}"
    assert b.db.begin_resume(NEW) == booked_version.DISCARDED
    assert b.db.get_run(NEW)["status"] == "timed_out"
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == OLD


def test_an_old_rejection_cannot_claim_an_approved_booking(booked):
    from src import booked_version

    b = booked
    assert b.c.prepare_new_version(OLD) is None
    with pytest.raises(ValueError, match="booking changed"):
        b.db.create_run(NEW, TOPIC, settings={f"version-of:{NEW}": OLD}, rejected_revision=1)
    assert b.db.get_run(NEW) is None
    assert booked_version.paused(b.db, OLD)
    b.db.create_run(NEW, TOPIC, settings={f"version-of:{NEW}": OLD})
    assert booked_version.owner(b.db, NEW) == OLD


@pytest.mark.parametrize("outcome", ["transferred", "restored"])
@pytest.mark.parametrize("change", ["unchanged", "decision_changed", "review_reset"])
def test_scheduler_pause_preserves_the_current_owner_after_a_booking_change(booked, monkeypatch, outcome, change):
    from src import control
    from src.db import REVIEW_RESET_PREFIX

    b = booked
    _start(b)
    if outcome == "transferred":
        _new_cut(b)
        b.c.schedule_run(NEW)
        current, stale = NEW, OLD
    else:
        b.db.update_run(NEW, "timed_out")
        current, stale = OLD, NEW

    monkeypatch.setattr(main, "release_hold_path", lambda: None)
    b.db.set_setting(control.PAUSED_KEY, "true")
    slot = {"booking": b.reel, "due": b.due.isoformat(), "when": main._scheduled_reel_claim}
    with pytest.raises(main._PausedBeforeUpload):
        b.db.claim_publication(current, **slot)
    assert b.db.booking_open(b.reel, owner=current)
    assert b.db.get_run(current)["status"] == "scheduled"

    b.db.set_setting(control.PAUSED_KEY, "false")
    b.db.set_setting(control.MAKING_PAUSED_KEY, "true")
    # The other run can retry on its own, but it does not own this appointment.
    b.db.create_run("unrelated", "02_topic")
    b.db.update_run("unrelated", "failed")
    assert not b.db.claim_publication("unrelated", **slot)
    assert not b.db.claim_publication(stale, **slot)
    if change == "decision_changed":
        with b.db._conn() as conn:
            conn.execute("UPDATE approvals SET revision=revision+1 WHERE run_id=?", (current,))
    elif change == "review_reset":
        b.db.set_setting(REVIEW_RESET_PREFIX + current, "waiting")
    assert b.db.claim_publication(current, **slot) is (change == "unchanged")
    assert not b.db.claim_publication(current, **slot)
    if change != "unchanged":
        assert b.db.get_run(current)["status"] == "scheduled"
        assert b.db.booking_open(b.reel, owner=current)


def test_the_confirmation_for_a_healthy_booking_does_not_threaten_cancellation(booked):
    text, _ = posting_view.confirm_new_version(booked.db, OLD)
    assert "cancelled" not in text and "hold" in text.lower() and "review" in text.lower()


def test_a_poster_that_read_the_slot_before_the_hold_cannot_use_it(booked):
    b = booked
    old, _ = b.db.list_scheduled_posts()
    _start(b)
    b.c.publish_run = lambda *a, **kw: pytest.fail("the original must remain held")
    b.c._post_booking(old, b.due)
    assert not b.db.booking_open(b.reel, b.due.isoformat())
    assert not b.db.list_scheduled_posts(("cancelled", "published", "unknown"))


CAPTION = ("On the far side of the quarry, an unfinished monument still lies in the place "
           "where workers began to carve it from the bedrock.")


def _new_cut(b, decision: str | None = "approved", master=None, actor="operator", run=NEW):
    from PIL import Image

    folder = b.root / run
    folder.mkdir()
    if not master:
        master = folder / "new-master.mp4"
        master.write_bytes(b"a different approved clip")
    deck = folder / "carousel"
    deck.mkdir()
    for n in range(1, 8):
        Image.new("RGB", (54, 96), (40, n * 20, 80)).save(deck / f"carousel_slide_{n:02d}.jpg")
    b.db.update_run(run, "pending_approval", master_video_path=master,
                    script_payload={"title": "The unfinished monument", "caption": CAPTION,
                                    "carousel_caption": "The unfinished monument in seven photos."})
    b.db.record_approval(run, TOPIC)
    if decision:
        assert b.db.update_approval_decision(run, decision, actor)
    return folder


def _old_ledger(b):
    from src import content_ledger as ledger

    def proposed(name):
        return ledger.PostPlan(topic_id=TOPIC, kind="reel", run_id=name, platforms=["facebook"], caption=CAPTION)

    ledger.record_booked(b.db, proposed(OLD), b.reel)
    return proposed


@pytest.mark.parametrize("waiting", [False, True])
def test_approval_keeps_the_same_slots_and_moves_the_material_and_duplicate_checks_together(booked, waiting):
    from src import content_ledger as ledger

    b = booked
    proposed = _old_ledger(b)
    if not waiting:
        assert b.db.update_scheduled_post(b.slides, "waiting", due_at=(b.due + timedelta(days=2)).isoformat(),
                                          expect="waiting")
    assert b.db.update_scheduled_post(b.reel, "pending", expect="pending",
                                      detail={"own_time": b.due.isoformat(), "old": "the old description"})
    posts = b.db.list_scheduled_posts(("pending", "waiting"))
    slots = {p["id"]: (p["kind"], p["due_at"], p["status"]) for p in posts}
    _start(b)
    folder = _new_cut(b)
    assert not ledger.check(b.db, proposed("different")).ok
    assert ledger.check(b.db, proposed(NEW)).ok
    assert not b.db.claim_publication(NEW)
    release = []
    b.c._require_release = lambda run, **kw: release.append((run["run_id"], kw))
    result = b.c.schedule_run(NEW)
    assert release == [(NEW, {"posting": False})]
    assert result["scheduled_for"] == b.due.isoformat()
    moved = b.db.list_scheduled_posts(("pending", "waiting"))
    assert {p["id"]: (p["kind"], p["due_at"], p["status"]) for p in moved} == slots
    assert {p["run_id"] for p in moved} == {NEW} and b.db.get_run(NEW)["status"] == "scheduled"
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == NEW
    post = next(p for p in moved if p["id"] == b.slides)
    assert len(post["files"]) == 7 and all(str(folder) in path for path in post["files"])
    assert next(p for p in moved if p["id"] == b.reel)["detail"] == {"own_time": b.due.isoformat()}
    assert not b.db.list_scheduled_posts(("cancelled", "published", "blocked"))
    assert not ledger.check(b.db, proposed("other")).ok
    assert {r["run_id"] for r in ledger._live_rows(b.db, "caption")} == {NEW}
    assert not b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())
    assert not b.db.claim_publication(OLD)
    for original in posts:
        assert not main._write_booking(b.db, original, "cancelled", expect=original["status"])
        b.c._post_booking(original, b.due)
    assert len(b.db.list_scheduled_posts(("pending", "waiting"))) == 2
    assert b.c.schedule_run(NEW)["already_booked"]


@pytest.mark.parametrize("fault", ["no decision", "auto", "old master", "early", "moved", "missing slide",
                                   "binding", "unknown", "dry run", "different slot", "release"])
def test_an_invalid_replacement_never_takes_ownership_of_any_booking(booked, fault, monkeypatch):
    from src.release import ReleaseBlocked

    b = booked
    before = _slots(b.db)
    _start(b)
    master = b.root / OLD / "master.mp4" if fault == "old master" else None
    folder = _new_cut(b, None if fault == "no decision" else "approved", master,
                      actor="auto-approve-flag" if fault == "auto" else "operator")
    if fault == "early":
        with b.db._conn() as conn:
            conn.execute("UPDATE approvals SET decision_timestamp='2000-01-01' WHERE run_id=?", (NEW,))
    elif fault == "moved":
        with b.db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET files_json='[]' WHERE id=?", (b.slides,))
    elif fault == "missing slide":
        (folder / "carousel" / "carousel_slide_04.jpg").unlink()
    elif fault == "binding":
        monkeypatch.setattr(b.c, "_binding_problem", lambda *a, **kw: "The signed review changed.")
    elif fault == "unknown":
        b.db.set_setting("short-flow:" + NEW, "unsettled")
    elif fault == "dry run":
        b.db.set_setting("run_mode:" + NEW, "dry_run")
    elif fault == "release":
        def refuse(*a, **kw):
            raise ReleaseBlocked("This review is incomplete.")
        monkeypatch.setattr(b.c, "_require_release", refuse)
    with pytest.raises(ReleaseBlocked):
        b.c.schedule_run(NEW, at=b.due + timedelta(days=4) if fault == "different slot" else None)
    assert _slots(b.db) == before
    assert {p["run_id"] for p in b.db.list_scheduled_posts()} == {OLD}
    assert not b.db.list_scheduled_posts(("published", "cancelled", "unknown"))


def test_an_interruption_writing_the_content_history_rolls_back_every_slot(booked, monkeypatch):
    import sqlite3

    from src import content_ledger as ledger
    from src.release import ReleaseBlocked

    b = booked
    _old_ledger(b)
    _start(b)
    _new_cut(b)
    real = ledger.write_entries

    def crash(conn, entries):
        assert real(conn, entries)
        raise sqlite3.OperationalError("interrupted")

    monkeypatch.setattr(ledger, "write_entries", crash)
    with pytest.raises(ReleaseBlocked):
        b.c.schedule_run(NEW)
    assert {p["run_id"] for p in b.db.list_scheduled_posts()} == {OLD}
    assert {r["run_id"] for r in ledger._live_rows(b.db, "caption")} == {OLD}
    assert not b.db.booking_open(b.reel)
    b.db.update_run(NEW, "failed")
    assert b.db.booking_open(b.reel)


@pytest.mark.parametrize("status", ["failed", "rejected", "cancelled", "timed_out"])
def test_rejection_and_timeout_return_the_future_appointments_even_after_delayed_callbacks(booked, status):
    b = booked
    before = _slots(b.db)
    _start(b)
    _new_cut(b, "rejected" if status == "rejected" else None)
    b.db.update_run(NEW, status)
    b.db.record_topic_status(TOPIC, "failed", NEW)
    assert b.db.get_run(OLD)["status"] == b.db.get_topic_by_id(TOPIC)["status"] == "scheduled"
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == OLD
    assert _slots(b.db) == before and b.db.booking_open(b.reel)
    assert not b.db.claim_publication(NEW)


def test_real_restart_restores_a_hold_that_never_started_and_rejects_a_late_start(booked, monkeypatch):
    b = booked
    assert b.c.prepare_new_version(OLD) is None
    assert not b.db.booking_open(b.reel)
    main.release_unstarted_regenerations(b.db)
    assert not b.db.booking_open(b.reel)
    earlier = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    with b.db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at=? WHERE run_id=?", (earlier, OLD))
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *a: 12)
    main.release_unstarted_regenerations(b.db)
    assert not b.db.booking_open(b.reel)
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda *a: None)
    main.release_unstarted_regenerations(b.db)
    assert b.db.booking_open(b.reel) and b.db.get_run(OLD)["status"] == "scheduled"
    with pytest.raises(ValueError, match="booking changed"):
        b.db.create_run(NEW, TOPIC, settings={f"version-of:{NEW}": OLD})


def test_a_time_that_passes_while_held_never_goes_out_late(booked, monkeypatch):
    from src import booked_version as hold

    b = booked
    _start(b)
    old_due = b.due

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return (old_due + timedelta(seconds=1)).astimezone(tz)

    monkeypatch.setattr(hold, "datetime", Later)
    with b.db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert hold.stopped(conn, NEW, Later.now(UTC).isoformat())
    blocked = b.db.list_scheduled_posts(("blocked",))
    assert {r["id"] for r in blocked} == {b.reel, b.slides}
    assert all(r["run_id"] == OLD and "new time" in r["detail"]["reason"] for r in blocked)
    assert not b.db.list_scheduled_posts(("pending", "published"))


def test_a_private_upload_record_created_after_the_offer_blocks_the_replacement(booked):
    from src import booked_version as hold, short_upload

    b = booked
    offer = hold.offer(b.db, OLD)
    assert offer
    short_upload.ensure_schema(b.db)
    short_upload._insert(b.db, OLD, "start", "private-1", {})
    assert hold.reserve(b.db, OLD, offer)
    assert not hold.paused(b.db, OLD)
    assert hold.offer(b.db, OLD) is None
    assert len(short_upload.copies(b.db, OLD)) == 1


def test_immediate_post_cannot_skip_a_replacements_appointments(booked, monkeypatch):
    from src import config
    from src.release import ReleaseBlocked

    b = booked
    _start(b)
    _new_cut(b)
    monkeypatch.setattr(config, "BACKUP_ENABLED", False)
    monkeypatch.setattr(b.c, "_approve_posting", lambda *a: "now")
    monkeypatch.setattr(b.c, "publish_run", lambda *a, **kw: pytest.fail("an immediate post was attempted"))
    before = _slots(b.db)
    with pytest.raises(ReleaseBlocked, match="original posting slots"):
        b.c._after_approval(NEW)
    assert _slots(b.db) == before


def test_an_upload_in_progress_or_a_live_slide_edit_prevents_the_hold(booked):
    from src import booked_version as hold, slide_fix

    b = booked
    plan = hold.offer(b.db, OLD)
    assert plan
    b.db.set_setting(slide_fix.KEY + OLD, '{"new":{"n":1}}')
    assert hold.offer(b.db, OLD) is None
    assert hold.reserve(b.db, OLD, plan)
    b.db.set_setting(slide_fix.KEY + OLD, "{}")
    assert b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())
    assert hold.reserve(b.db, OLD, plan)
    assert not hold.paused(b.db, OLD)


def test_a_scheduled_carousel_does_not_lose_its_own_decision_when_the_reel_changes(booked):
    from src import booked_version as hold, slide_fix

    b = booked
    b.db.set_setting(slide_fix.KEY + OLD, '{"used":{"n":4}}')
    assert hold.offer(b.db, OLD) is None
    assert b.db.booking_open(b.slides)


@pytest.mark.parametrize("claim", ["stale worker", "direct", "slot", "unblock"])
def test_a_missed_booking_needs_an_explicit_new_time_even_for_a_stale_worker(booked, claim, monkeypatch):
    from src import booked_version as hold

    b = booked
    old = next(p for p in b.db.list_scheduled_posts() if p["id"] == b.reel)
    _start(b)
    past = b.due + timedelta(seconds=10)
    with b.db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert hold.stopped(conn, NEW, past.isoformat())
    if claim == "stale worker":
        monkeypatch.setattr(b.c, "_post_one_due", lambda *a: pytest.fail("the time passed during a hold"))
        b.c._post_booking(old, past)
    elif claim == "direct":
        assert not b.db.claim_publication(OLD)
    elif claim == "slot":
        assert not b.db.claim_publication(OLD, booking=b.reel, due=old["due_at"])
    else:
        assert not b.db.update_scheduled_post(b.reel, "pending", owner=OLD, expect="blocked")
    assert len(b.db.list_scheduled_posts(("blocked",))) == 2
    later = (past + timedelta(days=1)).isoformat()
    assert b.db.update_scheduled_post(b.reel, "pending", due_at=later, owner=OLD, expect="blocked")
    assert not b.db.booking_open(b.reel, due=old["due_at"], owner=OLD)
    assert b.db.booking_open(b.reel, due=later, owner=OLD)
    assert b.db.claim_publication(OLD, booking=b.reel, due=later)


def test_booking_and_claim_race_has_exactly_one_winner(booked):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from src import booked_version as hold

    b = booked
    ticket = hold.offer(b.db, OLD)
    assert ticket
    gate = Barrier(2, timeout=15)

    def start_hold():
        gate.wait()
        return hold.reserve(b.db, OLD, ticket) is None

    def start_post():
        gate.wait()
        return b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempt, upload = pool.submit(start_hold), pool.submit(start_post)
        reserved, posting = attempt.result(), upload.result()
    assert reserved != posting
    assert reserved == hold.paused(b.db, OLD)
    assert b.db.get_run(OLD)["status"] == ("regenerate" if reserved else "publishing")


@pytest.mark.parametrize("error", ["exception", "decline"])
def test_failed_launch_without_a_child_keeps_the_original(booked, error):
    from src import booked_version as hold

    b = booked
    plan = hold.offer(b.db, OLD)

    def run(key):
        assert key == OLD and hold.paused(b.db, OLD)
        if error == "exception":
            raise RuntimeError("launch refused")
        return notifications.Outcome("The worker is busy.", done=False)

    if error == "exception":
        with pytest.raises(RuntimeError, match="launch refused"):
            main.new_version(b.c, OLD, run, expected=plan)
    else:
        result = main.new_version(b.c, OLD, run, expected=plan)
        assert isinstance(result, notifications.Outcome) and not result.done
    assert not hold.paused(b.db, OLD)
    assert b.db.get_run(OLD)["status"] == "scheduled"
    assert len(b.db.list_scheduled_posts()) == 2
    assert b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())


def test_replacement_cannot_drop_a_separate_consent(booked):
    b = booked
    due = (b.due + timedelta(days=1)).isoformat()
    text_post = b.db.add_scheduled_post(OLD, "fb_text", due, [])
    _start(b)
    _new_cut(b)
    b.c.schedule_run(NEW)
    posts = b.db.list_scheduled_posts()
    remaining = next(p for p in posts if p["id"] == text_post)
    assert remaining["run_id"] == OLD and remaining["due_at"] == due
    assert {p["run_id"] for p in posts if p["id"] != text_post} == {NEW}


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
@pytest.mark.parametrize("status", ["published", "unknown"])
@pytest.mark.parametrize("outcome", ["restore", "transfer"])
def test_an_independent_booking_can_finish_while_a_replacement_is_being_made(booked, kind, status, outcome):
    from src import booked_version as hold

    b = booked
    due = (b.due + timedelta(days=1)).isoformat()
    separate = b.db.add_scheduled_post(OLD, kind, due, [])
    _start(b)
    post = next(p for p in b.db.list_scheduled_posts() if p["id"] == separate)
    with b.c._photo_claim(post) as claimed:
        assert claimed
        b.db.record_publication(TOPIC, OLD, f"upload-post:{kind}", status, {"id": "fixture"})
        assert b.db.update_scheduled_post(separate, status, expect="posting")
    if outcome == "restore":
        b.db.update_run(NEW, "failed")
        owner = OLD
    else:
        _new_cut(b)
        b.c.schedule_run(NEW)
        owner = NEW
    assert not hold.paused(b.db, OLD)
    assert b.db.get_run(owner)["status"] == "scheduled"
    assert b.db.booking_open(b.reel, owner=owner)
    separate_post = next(p for p in b.db.list_scheduled_posts((status,)) if p["id"] == separate)
    assert separate_post["run_id"] == OLD and separate_post["due_at"] == due
    assert b.db.list_publications(OLD)[0]["status"] == status


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
def test_a_separate_future_post_does_not_block_the_replacement_of_a_replacement(booked, kind):
    from src import booked_version as hold

    b = booked
    due = (b.due + timedelta(days=1)).isoformat()
    separate = b.db.add_scheduled_post(OLD, kind, due, [])
    _current_cut(b, NEW)
    assert hold.offer(b.db, NEW)
    assert b.c.prepare_new_version(NEW) is None
    assert hold.paused(b.db, NEW)
    post = next(p for p in b.db.list_scheduled_posts() if p["id"] == separate)
    assert post["run_id"] == OLD and post["due_at"] == due and post["status"] == "pending"


@pytest.mark.parametrize("channel", ["upload-post", "upload-post:carousel", "upload-post:fb_text_legacy", ""])
@pytest.mark.parametrize("status", ["published", "unknown"])
def test_a_reel_or_unknown_channel_receipt_still_blocks_restoration(booked, channel, status):
    from src import booked_version as hold

    b = booked
    _start(b)
    b.db.record_publication(TOPIC, OLD, channel, status, {})
    b.db.update_run(NEW, "failed")
    assert hold.paused(b.db, OLD) and not b.db.booking_open(b.reel)


def test_a_second_requested_replacement_owns_the_appointment_only_after_its_review(booked):
    from src import booked_version as hold

    b = booked
    _start(b)
    _new_cut(b, decision="regenerate")
    b.db.update_run(NEW, "regenerate")
    third = "third_video"
    b.db.create_run(third, TOPIC, settings={f"version-of:{third}": NEW, f"run_mode:{third}": "live"})
    assert hold.owner(b.db, third) == OLD
    assert not hold.owner(b.db, NEW)
    b.db.update_run(NEW, "failed")
    assert hold.paused(b.db, OLD)
    assert not b.db.claim_publication(NEW)
    b.db.update_run(third, "failed")
    assert not hold.paused(b.db, OLD)
    assert b.db.get_run(OLD)["status"] == "scheduled"
    assert b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())


def test_old_time_buttons_and_undo_do_not_move_a_new_owner(booked, monkeypatch):
    from src import own_time

    b = booked
    stale = next(p for p in b.db.list_scheduled_posts() if p["id"] == b.reel)
    _start(b)
    _new_cut(b)
    b.db.set_setting(own_time.UNDO + str(b.reel), '{"before":[],"after":[]}')
    b.c.schedule_run(NEW)
    assert not b.db.get_setting(own_time.UNDO + str(b.reel))
    monkeypatch.setattr(own_time, "_moved", lambda db, target, at: (at.isoformat(), None))
    assert not own_time._move(b.db, {"post": stale}, b.due + timedelta(days=2))
    assert b.db.booking_open(b.reel, b.due.isoformat(), NEW)


def test_book_again_gives_missed_followers_a_new_time_or_returns_them_to_the_normal_queue(booked, monkeypatch):
    from src import booked_version as hold, config, post_schedule

    b = booked
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    tick = b.db.add_scheduled_post(OLD, "tiktok", (b.due + timedelta(hours=1)).isoformat(), [])
    _start(b)
    with b.db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert hold.stopped(conn, NEW, (b.due + timedelta(hours=1)).isoformat())
    assert len(b.db.list_scheduled_posts(("blocked",))) == 3
    slot = b.due + timedelta(days=4)
    monkeypatch.setattr(b.c, "_rebook_problem", lambda *a: "")
    monkeypatch.setattr(b.c, "_reel_slot", lambda *a: slot)
    monkeypatch.setattr(b.c, "_booked_reel_days", lambda *a: set())
    monkeypatch.setattr(b.c, "_rebook_tiktok", lambda *a: [])
    assert "booked again for" in b.c.move_post(b.reel)
    assert not b.db.list_scheduled_posts(("blocked",))
    after = {p["id"]: p for p in b.db.list_scheduled_posts()}
    assert sorted(after) == sorted((tick, b.reel, b.slides))
    assert after[b.slides]["status"] == "waiting" and not after[b.slides]["due_at"]
    assert after[b.slides]["files"] == ["old-slide.png"]
    assert after[tick]["status"] == "pending"
    assert after[tick]["due_at"] == post_schedule.follower_time("tiktok", slot).astimezone(UTC).isoformat()
    assert b.db.claim_publication(OLD, booking=b.reel, due=slot.isoformat())


@pytest.mark.parametrize("change", ["master", "title", "revision", "rehearsal", "unexpected status"])
def test_the_invitation_is_only_for_the_current_video_and_appointment(booked, change):
    from src import booked_version as hold

    b = booked
    plan = hold.offer(b.db, OLD)
    assert plan
    if change == "master":
        (b.root / OLD / "master.mp4").write_bytes(b"other Reel")
    elif change == "title":
        b.db.update_run(OLD, "scheduled", script_payload={"title": "New version"})
    elif change == "revision":
        with b.db._conn() as conn:
            conn.execute("UPDATE approvals SET revision=revision+1 WHERE run_id=?", (OLD,))
    elif change == "rehearsal":
        b.db.set_setting(rehearsal.FOUND + str(b.reel), '{"problem":"cannot post"}')
    else:
        with b.db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status='pending', due_at=? WHERE id=?",
                         ((b.due + timedelta(days=1)).isoformat(), b.slides))
        assert not hold.offer(b.db, OLD)
    assert hold.reserve(b.db, OLD, plan)
    assert not hold.paused(b.db, OLD)


@pytest.mark.parametrize("kind", ["reel", "carousel"])
def test_cancel_on_an_earlier_version_never_cancels_the_new_booking(booked, kind):
    from src import control

    b = booked
    handler = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"cancelpost": b.c.cancel_post})
    pid = b.reel if kind == "reel" else b.slides
    _, buttons = posting_view.confirm_cancel(b.db, pid)
    earlier = buttons[0][0]["callback_data"]
    _start(b)
    _new_cut(b)
    b.c.schedule_run(NEW)
    # The real dispatcher receives the callback as two parameters.
    handler(*earlier.split(":", 1))
    assert len(b.db.list_scheduled_posts()) == 2
    assert {p["run_id"] for p in b.db.list_scheduled_posts()} == {NEW}
    _, buttons = posting_view.confirm_cancel(b.db, pid)
    current = buttons[0][0]["callback_data"]
    assert earlier != current and len(current.encode()) <= 64
    handler(*current.split(":", 1))
    assert not b.db.booking_open(pid)


def test_a_photo_cancel_checked_before_the_transfer_is_refused_inside_its_write(booked):
    b = booked
    _start(b)
    _new_cut(b)
    b.c.schedule_run(NEW)
    assert not b.db.cancel_photo_booking(b.slides, owner=OLD)
    assert b.db.booking_open(b.slides, owner=NEW)


def test_the_review_shows_the_exact_slot_and_a_different_promise_prevents_the_transfer(booked, monkeypatch):
    from src import config, publishable, telegram_state
    from src.release import ReleaseBlocked

    b = booked
    _start(b)
    monkeypatch.setattr(config, "POST_SCHEDULING", True)
    _new_cut(b, None)
    plan = publishable.schedule(b.db, posting="slot", topic_id=TOPIC, run_id=NEW)
    assert plan["slot"] == b.due.isoformat() and plan["posting"] == "slot"
    changed = publishable.as_planned(b.db, NEW, {"posting": "slot", "slot": "old"})
    assert changed["slot"] == b.due.isoformat()
    late = publishable.schedule(b.db, b.due, posting="slot", topic_id=TOPIC, run_id=NEW)
    assert not late["slot"] and late["scheduling_hold"]
    assert b.db.update_approval_decision(NEW, "approved", "operator")
    telegram_state.initialize(b.db)
    telegram_state.put(b.db, publishable.PROMISED, NEW, {"slot": (b.due + timedelta(hours=17)).isoformat()})
    with pytest.raises(ReleaseBlocked):
        b.c.schedule_run(NEW)
    telegram_state.put(b.db, publishable.PROMISED, NEW, {"slot": changed["slot"]})
    assert b.c.schedule_run(NEW)["scheduled_for"] == plan["slot"]


def test_queued_work_survives_reconciliation_and_cancelling_it_returns_the_appointment(booked):
    import json

    from src import booked_version as hold, control

    b = booked
    assert b.c.prepare_new_version(OLD) is None
    b.db.set_setting(control.MANUAL_QUEUE_KEY, json.dumps([{"extra": ["--regenerate-from", OLD]}]))
    assert not hold.reconcile(b.db, 0, lambda *a: None)
    assert hold.paused(b.db, OLD)
    assert control.unqueue_run(b.db, OLD)
    assert not hold.paused(b.db, OLD)
    assert b.db.get_run(OLD)["status"] == "scheduled"
    assert b.db.booking_open(b.reel)


def test_a_crash_before_the_review_record_recovers_only_after_grace(booked):
    from src import booked_version as hold

    b = booked
    _start(b)
    b.db.update_run(NEW, "pending_approval")
    assert not hold.reconcile(b.db, 3600, lambda *a: None)
    assert not hold.reconcile(b.db, 0, lambda *a: 42)
    assert hold.reconcile(b.db, 0, lambda *a: None) == [OLD]
    assert b.db.get_run(NEW)["status"] == "failed"
    assert b.db.booking_open(b.reel)


def test_a_late_starved_topic_receipt_leaves_the_approved_original_in_control(booked):
    b = booked
    _start(b)
    b.db.update_run(NEW, "failed")
    b.db.record_topic_status(TOPIC, "fact_starved", NEW)
    topic = b.db.get_topic_by_id(TOPIC)
    assert topic["last_run_id"] == OLD and topic["status"] == "scheduled"


@pytest.mark.parametrize("button", ["keepbookask", "keepbook", "holdbook", "keepbookno"])
@pytest.mark.parametrize("clean", [True, False])
def test_a_booking_button_reaches_the_handler_through_telegram(booked, monkeypatch, button, clean):
    from tests.test_ui01a_notifications_panel import make_bot

    from src import booked_version as hold, config, control, review_panel, telegram_bot, telegram_ui

    b = booked
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean)
    if button == "keepbookno":
        _, rows = hold.confirmation(b.db, OLD, hold.offer(b.db, OLD))
    else:
        _start(b)
        _new_cut(b, None)
        _, rows = hold.status(b.db, OLD)
        if button != "keepbookask":
            invitation = next(cell["callback_data"] for row in rows for cell in row
                              if "keepbookask:" in cell["callback_data"])
            _, rows = hold.keep(b.db, *invitation.split(":", 1))
    data = next(cell["callback_data"] for row in rows for cell in row
                if cell["callback_data"].split(":", 1)[0].removeprefix("v2.") == button)
    assert len(data.encode()) <= 64
    bot, _ = make_bot(b.db, monkeypatch)
    bot._chat_moved_at = 0.0
    b.db.set_setting(review_panel.CHAT_MOVED, "0")
    handler = control.make_command_handler(b.db, lambda: None, lambda: "")
    called = []

    def dispatch(command, target):
        called.append((command, target))
        return handler(command, target)

    bot._process_update({"update_id": 1, "callback_query": {
        "id": "booking-tap", "data": data, "from": {"id": 7, "first_name": "Op"},
        "message": {"message_id": 9000, "chat": {"id": 100}}}}, dispatch)
    bot.drain()
    assert tuple(data.split(":", 1)) in called
    assert data.startswith("v2.") and not telegram_bot.old_button(data)
    assert not telegram_ui.replayable(data)
    assert telegram_ui.opens_only(data) == (button == "keepbookask")
    assert (data.partition(":")[0] in telegram_ui.HELD_BACK) == (button != "keepbookask")
    assert hold.paused(b.db, OLD) == (button in ("keepbookask", "holdbook"))
    if button == "keepbook":
        assert b.db.get_approval(NEW)["decision"] == "rejected"
    if button == "holdbook":
        assert b.db.get_approval(NEW)["decision"] == "pending"


@pytest.mark.parametrize("action", ["keep", "resend", "leave", "approve"])
def test_the_held_card_can_close_only_the_exact_pending_review(booked, action):
    from src import booked_version as hold, control

    b = booked
    _start(b)
    _new_cut(b, None)
    b.db.mark_review_stale(NEW)
    handler = control.make_command_handler(b.db, lambda: None, lambda: "")
    text, rows = hold.status(b.db, OLD)
    invitation = next(button["callback_data"] for row in rows for button in row
                      if button["callback_data"].startswith("v2.keepbookask:"))
    confirm = handler(*invitation.split(":", 1))
    assert isinstance(confirm, tuple)
    _, rows = confirm
    yes, no = rows[0][0]["callback_data"], rows[1][0]["callback_data"]
    assert len(yes.encode()) <= 64 and "hold" in text
    if action == "resend":
        b.db.record_approval(NEW, TOPIC, 713)
    if action == "approve":
        assert b.db.update_approval_decision(NEW, "approved", "operator")
    if action == "leave":
        handler(*no.split(":", 1))
    handler(*yes.split(":", 1))
    if action == "keep":
        assert b.db.get_run(OLD)["status"] == "scheduled" and b.db.booking_open(b.reel)
        assert b.db.get_approval(NEW)["decision"] == "rejected"
        assert not b.db.update_approval_decision(NEW, "approved", "cli")
        assert not b.db.claim_publication(NEW)
    else:
        assert hold.paused(b.db, OLD) and not b.db.booking_open(b.reel)


def test_a_declined_replacement_does_not_answer_yes_later(booked):
    from src import booked_version as hold, control

    b = booked
    calls = []
    handler = control.make_command_handler(b.db, lambda: None, lambda: "",
                                           run_actions={"newversion": lambda *a, **kw: calls.append(a)})
    plan = hold.offer(b.db, OLD)
    assert plan
    _, rows = hold.confirmation(b.db, OLD, plan)
    handler(*rows[1][0]["callback_data"].split(":", 1))
    handler(*rows[0][0]["callback_data"].split(":", 1))
    assert not calls and not hold.paused(b.db, OLD)


@pytest.mark.parametrize("case", ["ordinary", "current", "stale", "during_hold"])
def test_undo_requires_cancellation_of_the_booking_shown_on_the_review(booked, monkeypatch, case):
    from src import control, review_panel

    b = booked
    handler = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"cancelpost": b.c.cancel_post})
    if case in ("current", "during_hold"):
        _start(b)
    if case == "current":
        _new_cut(b)
        b.c.schedule_run(NEW)
    run = NEW if case == "current" else OLD
    panel = review_panel.ReviewPanel(SimpleNamespace(db=b.db))
    closed, back = [], []
    monkeypatch.setattr(panel, "undo_until", lambda *a: panel.clock() + 60)
    monkeypatch.setattr(panel, "_taken_back", back.append)
    monkeypatch.setattr(panel, "_redraw_notes", lambda: None)
    monkeypatch.setattr(panel, "redraw_decided", lambda *a: None)
    monkeypatch.setattr(notifications, "close_key", lambda db, key, *a: closed.append(key))
    undo = panel._undo_item(run, handler)
    assert callable(undo)
    if case == "stale":
        _start(b)
        _new_cut(b)
        b.c.schedule_run(NEW)
    undo()
    if case in ("ordinary", "current"):
        assert not b.db.list_scheduled_posts()
        assert back == [run] and "posted:" + run in closed
    else:
        assert not back and "posted:" + run not in closed
        owner = NEW if case == "stale" else OLD
        assert [p["run_id"] for p in b.db.list_scheduled_posts()] == [owner, owner]


def _keep_button(b):
    from src import booked_version as hold

    _, rows = hold.keep(b.db, "v2.keepbookask", b.db.run_key(OLD))
    return rows[0][0]["callback_data"].split(":", 1)


def test_an_old_review_cannot_make_a_held_topic_eligible_for_another_run(booked):
    from src.db import REVIEW_STALE_PREFIX, PipelineDatabase

    b = booked
    _start(b)
    b.db.record_topic_status(TOPIC, "in_production", NEW)
    _new_cut(b, None)
    assert b.db.mark_review_stale(NEW)
    b.db.set_setting(REVIEW_STALE_PREFIX + NEW, (datetime.now(UTC) - timedelta(days=8)).isoformat())
    reopened = PipelineDatabase(b.db.db_path)
    assert TOPIC in reopened.topic_holds()


@pytest.mark.parametrize("case", ["started", "booked", "separate_slot"])
def test_keep_cannot_overwrite_another_owner_or_open_two_reels(booked, case):
    from src import booked_version as hold

    b = booked
    _start(b)
    _new_cut(b, None)
    command, args = _keep_button(b)
    b.db.create_run("third", TOPIC)
    b.db.record_topic_status(TOPIC, "in_production", "third")
    if case != "started":
        b.db.update_run("third", "scheduled")
        b.db.add_scheduled_post("third", "reel", (b.due + timedelta(days=3)).isoformat(), [])
        b.db.record_topic_status(TOPIC, "scheduled", "third")
    if case == "separate_slot":
        b.db.record_topic_status(TOPIC, "in_production", NEW)
    before = b.db.get_topic_by_id(TOPIC)
    hold.keep(b.db, command, args)
    assert b.db.get_topic_by_id(TOPIC) == before
    assert hold.paused(b.db, OLD) and not b.db.booking_open(b.reel)
    assert not b.db.get_approval(NEW)["decision"] or b.db.get_approval(NEW)["decision"] == "pending"


@pytest.mark.parametrize("step", ["offer", "reserve"])
def test_telegram_approval_evidence_is_required_even_before_making_a_replacement(booked, monkeypatch, step):
    from src import booked_version as hold, telegram_state

    b = booked
    ticket = hold.offer(b.db, OLD)
    assert ticket

    def changed(db, run, *, require_approval):
        assert run == OLD and require_approval
        return "The approved thumbnail has changed."

    monkeypatch.setattr(telegram_state, "publication_problem", changed)
    if step == "offer":
        assert not hold.offer(b.db, OLD)
    else:
        assert hold.reserve(b.db, OLD, ticket)
    assert not hold.paused(b.db, OLD) and b.db.booking_open(b.reel)


@pytest.mark.parametrize("action", ["reject", "keep", "transfer", "reserve"])
def test_slow_checks_cannot_hand_over_or_reopen_an_appointment_after_its_time(booked, monkeypatch, action):
    from src import booked_version as hold, booking_transfer, content_ledger, telegram_state
    from src.release import ReleaseBlocked

    b = booked
    late = False

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return b.due if late else datetime.now(UTC)

    def pass_time(fn, at=1):
        calls = 0

        def slow(*args, **kw):
            nonlocal late, calls
            result = fn(*args, **kw)
            calls += 1
            if calls == at:
                late = True
            return result
        return slow

    if action == "reserve":
        ticket = hold.offer(b.db, OLD)
        assert ticket
        monkeypatch.setattr(hold, "datetime", Clock)
        monkeypatch.setattr(telegram_state, "publication_problem", pass_time(telegram_state.publication_problem))
        assert hold.reserve(b.db, OLD, ticket)
        assert late and not hold.paused(b.db, OLD)
        return
    _start(b)
    _new_cut(b, None if action == "keep" else "approved" if action == "transfer" else "rejected")
    if action == "transfer":
        monkeypatch.setattr(booking_transfer, "datetime", Clock)
        monkeypatch.setattr(content_ledger, "write_entries", pass_time(content_ledger.write_entries))
        with pytest.raises(ReleaseBlocked):
            b.c.schedule_run(NEW)
        assert hold.paused(b.db, OLD)
        assert [p["run_id"] for p in b.db.list_scheduled_posts()] == [OLD, OLD]
    else:
        command, args = _keep_button(b) if action == "keep" else ("", "")
        monkeypatch.setattr(hold, "datetime", Clock)
        monkeypatch.setattr(hold, "_unchanged", pass_time(hold._unchanged, 3 if action == "keep" else 1))
        if action == "keep":
            assert hold.keep(b.db, command, args)[0] == hold.MISSED
        else:
            b.db.update_run(NEW, "rejected")
        assert len(b.db.list_scheduled_posts(("blocked",))) == 2
        assert not hold.paused(b.db, OLD)
    assert late and not b.db.booking_open(b.reel)


@pytest.mark.parametrize("outcome", ["failed", "timed_out", "rejected", "keep"])
def test_an_abandoned_replacement_never_restarts_over_the_kept_original(booked, monkeypatch, outcome):
    from src import booked_version as hold, config, control

    b = booked
    _start(b)
    folder = _new_cut(b, "rejected" if outcome == "rejected" else None)
    monkeypatch.setattr(config, "OUTPUT_DIR", b.root)
    (folder / "checkpoints.json").write_text('{"script":{}}')
    (folder / "verified_script.json").write_text("{}")
    if outcome == "keep":
        hold.keep(b.db, *_keep_button(b))
    else:
        if outcome != "rejected":
            b.db.reset_approval(NEW)
        b.db.update_run(NEW, outcome)
    assert b.db.booking_open(b.reel)
    assert NEW not in {r["run_id"] for r in control.rerenderable_runs(b.db)}
    assert b.c.rerender_refusal(NEW)
    assert b.c.remake_args(NEW) == []
    with pytest.raises(main.ResumeRefused, match="replaced"):
        b.c.resume_run(NEW)
    with pytest.raises(main.ResumeRefused, match="replaced"):
        b.c.regenerate_from(NEW)
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == OLD


def test_a_resume_that_passed_its_first_check_before_reversion_cannot_claim_a_discarded_cut(booked):
    from src import booked_version as hold

    b = booked
    _start(b)
    assert not hold.returned(b.db, NEW)
    b.db.update_run(NEW, "timed_out")
    assert b.db.booking_open(b.reel)
    with pytest.raises(ValueError, match="replaced"):
        b.db.update_run(NEW, "producing")
    assert b.db.get_run(NEW)["status"] == "timed_out"
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == OLD


@pytest.mark.parametrize("stage", ["working", "scheduled"])
@pytest.mark.parametrize("late", ["failed", "rejected", "queued", "cancelled", "fact_starved", "in_production"])
def test_a_discarded_cut_cannot_write_over_a_later_owner(booked, stage, late):
    b = booked
    _start(b)
    b.db.update_run(NEW, "failed")
    later = "later_cut"
    _start(b, run=later)
    b.db.record_topic_status(TOPIC, "in_production", later)
    _new_cut(b, run=later)
    if stage == "scheduled":
        b.c.schedule_run(later)
    before = b.db.get_topic_by_id(TOPIC)
    b.db.record_topic_status(TOPIC, late, NEW)
    assert b.db.get_topic_by_id(TOPIC) == before
    if stage == "working":
        b.c.schedule_run(later)
    assert {p["run_id"] for p in b.db.list_scheduled_posts()} == {later}
    assert b.db.booking_open(b.reel, owner=later)
    assert TOPIC not in {t["id"] for t in b.db.ranked_topics()}


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("phase", ["choice", "visibility"])
def test_a_changed_private_release_waits_an_hour_instead_of_polling_every_minute(
        booked, monkeypatch, owner, phase):
    from src import config, short_upload as shorts

    b = booked
    _current_cut(b, owner)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS_PRIVACY", "public")
    monkeypatch.setattr(shorts, "switched_on", lambda: True)
    shorts.ensure_schema(b.db)
    assert shorts._insert(b.db, owner, "start", "fixture", {}, at=b.due - timedelta(minutes=30))
    row = shorts.copies(b.db, owner)[0]
    assert shorts._move(b.db, row, "named", video_id="fixture")
    assert shorts._move(b.db, row, "shown_private")
    assert b.db.claim_publication(owner, booking=b.reel, due=b.due.isoformat())
    b.db.update_run(owner, "published")
    shorts.owe(b.db, owner, b.due)
    reads = []

    def read(ids):
        reads.append(ids)
        return {"fixture": "private"}

    publisher = SimpleNamespace(voice_gate=lambda *a: {"blocked": False})
    sender = shorts.PrivateShorts(b.db, publisher, lambda _: {"metadata": {}}, lambda _: True)
    monkeypatch.setattr(shorts, "YouTubeVideos", lambda *a: SimpleNamespace(read=read))
    monkeypatch.setattr(sender, "_public_upload", lambda *a: False)
    monkeypatch.setattr(shorts, "form_uploaded", lambda *a: {})
    monkeypatch.setattr(shorts, "youtube_short_fields", lambda *a: {"first_comment": ""})
    if phase == "visibility":
        assert sender._choose(row, b.due, "")
    _damage_approval(b.db, owner, "revision")
    calls = []
    for minute in (0, 1, 2, 59):
        now = b.due + timedelta(minutes=minute)
        for run in sender.releases_due(now):
            calls.append(sender._release(None, run, now, None))
    assert calls == [{"state": "held", "tell": ["held"]}] and reads == [["fixture"]]
    waiting = shorts.copies(b.db, owner)[0]
    assert "approval" in waiting["detail"]["why"] and not waiting["detail"].get("changed")
    assert waiting["next_at"] == (b.due + timedelta(hours=1)).timestamp()
    assert waiting["state"] == ("private" if phase == "choice" else "releasing")
    assert sender.releases_due(b.due + timedelta(hours=1)) == [owner]
    assert not b.db.list_publications(owner)


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("channel", ["upload-post:fb_text", "upload-post:fb_photo", "facebook",
                                     "upload-post:fb_text_legacy", ""])
@pytest.mark.parametrize("status", ["published", "unknown"])
def test_booking_confirmation_checks_the_reel_receipt_through_the_real_button(booked, owner, channel, status):
    from src import booked_version as hold, control

    b = booked
    _current_cut(b, owner)
    before = _slots(b.db)
    ran = []

    def launch(source):
        assert hold.paused(b.db, source)
        ran.append(source)
        return "Replacement queued."

    def request(source, future=None):
        return main.new_version(b.c, source, launch, expected=future)

    handler = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"newversion": request})
    _, rows = handler("newversionask", str(b.db.run_key(owner)))
    button = rows[0][0]["callback_data"]
    assert button.startswith("newversion:")
    b.db.record_publication(TOPIC, owner, channel, status, {})
    handler(*button.split(":", 1))
    safe = channel in ("upload-post:fb_photo", "upload-post:fb_text")
    assert ran == ([owner] if safe else [])
    assert hold.paused(b.db, owner) == safe
    assert b.db.get_run(owner)["status"] == ("regenerate" if safe else "scheduled")
    assert _slots(b.db) == before
    assert b.db.list_publications(owner)[0]["status"] == status
    handler(*button.split(":", 1))
    assert ran == ([owner] if safe else [])


@pytest.mark.parametrize("channel", ["upload-post:fb_photo", "upload-post:fb_text", "youtube-shorts", "facebook"])
def test_booking_confirmation_rechecks_a_receipt_after_the_panel_and_offer(booked, monkeypatch, channel):
    from src import booked_version as hold

    b = booked
    _current_cut(b, OLD)
    plan, reserve = hold.offer(b.db, OLD), hold.reserve
    assert plan

    def late(db, run, accepted):
        db.record_publication(TOPIC, run, channel, "unknown", {})
        return reserve(db, run, accepted)

    monkeypatch.setattr(hold, "reserve", late)
    refusal = b.c.prepare_new_version(OLD, expected=plan)
    safe = channel in ("upload-post:fb_photo", "upload-post:fb_text")
    assert (refusal is None) == safe
    assert hold.paused(b.db, OLD) == safe
    assert b.db.get_run(OLD)["status"] == ("regenerate" if safe else "scheduled")


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
@pytest.mark.parametrize("status", ["published", "unknown", "failed"])
@pytest.mark.parametrize("when", ["during_review", "after_transfer"])
def test_a_separate_facebook_post_cannot_disqualify_the_real_successor(booked, monkeypatch, kind, status, when):
    from src.review_evidence import ReviewEvidence

    b = booked
    due = (b.due + timedelta(days=1)).isoformat()
    separate = b.db.add_scheduled_post(OLD, kind, due, [])
    _start(b)
    _new_cut(b, decision=None)
    if when == "after_transfer":
        assert b.db.update_approval_decision(NEW, "approved", "operator")
        b.c.schedule_run(NEW)
    post = next(p for p in b.db.list_scheduled_posts() if p["id"] == separate)
    with b.c._photo_claim(post) as claimed:
        assert claimed
        b.db.record_publication(TOPIC, OLD, f"upload-post:{kind}", status, {})
        assert b.db.update_scheduled_post(separate, status, expect="posting")
    assert not b.db.made_again(NEW) and not b.db.made_again(NEW, video=True)
    assert not ReviewEvidence.load(b.db, NEW).again
    if when == "during_review":
        assert b.db.update_approval_decision(NEW, "approved", "operator")
        b.c.schedule_run(NEW)
    assert b.db.booking_open(b.reel, owner=NEW)
    assert not b.db.made_again(NEW, posting=True)

    class FollowingGate(Exception):
        pass

    def next_check(*a):
        raise FollowingGate

    monkeypatch.setattr(b.c, "_require_binding", lambda *a: None)
    monkeypatch.setattr(b.c, "_need_second_check", next_check)
    token = main._POSTING_BOOKING.set(b.reel)
    try:
        with pytest.raises(FollowingGate):
            main.PipelineCoordinator._require_release(b.c, b.db.get_run(NEW), recheck=False)
    finally:
        main._POSTING_BOOKING.reset(token)


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
@pytest.mark.parametrize("status", ["published", "unknown"])
def test_a_prior_facebook_post_cannot_hide_a_late_reel_receipt(booked, kind, status):
    from src.release import ReleaseBlocked

    b = booked
    b.db.record_publication(TOPIC, OLD, f"upload-post:{kind}", "published", {})
    _current_cut(b, NEW)
    assert not b.db.made_again(NEW, posting=True)
    b.db.record_publication(TOPIC, OLD, "upload-post", status, {})
    assert b.db.made_again(NEW, posting=True) == OLD
    token = main._POSTING_BOOKING.set(b.reel)
    try:
        with pytest.raises(ReleaseBlocked, match="made again since"):
            main.PipelineCoordinator._require_release(b.c, b.db.get_run(NEW), recheck=False)
    finally:
        main._POSTING_BOOKING.reset(token)


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo", "reel", "carousel", "fb_text_legacy"])
@pytest.mark.parametrize("status", ["pending", "published", "unknown"])
def test_a_separate_facebook_post_does_not_take_the_reviewers_immediate_undo(db, kind, status):
    run = "fresh_panel"
    db.create_run(run, TOPIC)
    db.update_run(run, "pending_approval")
    revision = db.record_approval(run, TOPIC, 802)
    assert db.update_approval_decision(run, "rejected", "operator")
    if status == "pending":
        db.add_scheduled_post(run, kind, (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    else:
        channel = "upload-post" if kind == "reel" else f"upload-post:{kind}"
        db.record_publication(TOPIC, run, channel, status, {})
    expected = kind in ("fb_text", "fb_photo")
    assert db.undo_review_decision(run, "rejected", 802, 120, revision=revision) == expected
    assert db.get_approval(run)["decision"] == ("pending" if expected else "rejected")


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo", "fb_text_archive", "carousel", "reel"])
@pytest.mark.parametrize("state", ["published", "unknown", "failed"])
def test_a_restored_booking_can_be_cancelled_despite_an_independent_post(booked, kind, state):
    from src import control

    b = booked
    independent = kind in ("fb_photo", "fb_text")
    post = b.db.add_scheduled_post(OLD, kind, b.due.isoformat(), []) if independent else None
    _start(b)
    if post:
        assert b.db.update_scheduled_post(post, state, expect="pending")
    if independent:
        b.db.record_publication(TOPIC, OLD, f"upload-post:{kind}", state, {})
    b.db.update_run(NEW, "failed")
    assert b.db.booking_open(b.reel, owner=OLD)
    if not independent:
        channel = "upload-post" if kind == "reel" else f"upload-post:{kind}"
        b.db.record_publication(TOPIC, OLD, channel, state, {})
    handler = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"cancelpost": b.c.cancel_post})
    _, buttons = posting_view.confirm_cancel(b.db, b.reel)
    handler(*buttons[0][0]["callback_data"].split(":", 1))
    cancelled = independent or state == "failed"
    assert b.db.booking_open(b.reel, owner=OLD) != cancelled
    assert {p["id"] for p in b.db.list_scheduled_posts(("cancelled",))} == ({b.reel, b.slides} if cancelled else set())
    if post:
        assert post in {p["id"] for p in b.db.list_scheduled_posts((state,), run_id=OLD)}


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
@pytest.mark.parametrize("state", ["unknown", "published"])
@pytest.mark.parametrize("transfer", [False, True])
def test_a_separate_post_leaves_booked_undo_available(booked, monkeypatch, kind, state, transfer):
    from src import control, review_panel

    b = booked
    _start(b)
    if transfer:
        _new_cut(b)
        b.c.schedule_run(NEW)
    else:
        b.db.update_run(NEW, "failed")
    run = NEW if transfer else OLD
    post = b.db.add_scheduled_post(run, kind, b.due.isoformat(), [], status=state)
    b.db.record_publication(TOPIC, run, f"upload-post:{kind}", state, {})
    handler = control.make_command_handler(b.db, lambda: None, lambda: "", run_actions={"cancelpost": b.c.cancel_post})
    panel = review_panel.ReviewPanel(SimpleNamespace(db=b.db))
    back = []
    monkeypatch.setattr(panel, "_taken_back", back.append)
    monkeypatch.setattr(panel, "_redraw_notes", lambda: None)
    monkeypatch.setattr(panel, "redraw_decided", lambda *a: None)
    undo = panel._undo_item(run, handler)
    assert callable(undo)
    undo()
    assert back == [run] and not b.db.booking_open(b.reel)
    assert [p["id"] for p in b.db.list_scheduled_posts((state,), run_id=run)] == [post]


@pytest.mark.parametrize("problem", ["warning", "blocked", "healthy"])
@pytest.mark.parametrize("change", ["during_upload", "already_selected", "claim", "preflight",
                                    "request_id", "video_id", "content", "uncertain"])
def test_private_short_before_first_replacement(booked, monkeypatch, problem, change):
    import json
    from contextlib import nullcontext
    from src import booked_version, short_upload as shorts
    from src.publisher import MetaPublisher

    b = booked
    now = b.due - timedelta(hours=1)
    attempted, prepared, requests = [], [], []
    monkeypatch.setattr(shorts, "switched_on", lambda: True)
    pub = MetaPublisher.__new__(MetaPublisher)
    monkeypatch.setattr(pub, "publishers", [], raising=False)
    monkeypatch.setattr(pub, "short_action", lambda *a: nullcontext(True))
    monkeypatch.setattr(pub, "voice_gate", lambda *a: {"blocked": False})
    monkeypatch.setattr(rehearsal, "would_not_post",
                        lambda db, pid: rehearsal._found(db, pid).get("problem", ""))

    def prepare(run):
        prepared.append(run)
        if change == "during_upload":
            attempted.append(b.c.prepare_new_version(run, expected=plan))
        elif change not in ("already_selected", "claim"):
            raise ValueError("preflight could not check this upload")
        return {"run_id": run}

    sender = shorts.PrivateShorts(b.db, pub, prepare, lambda run: True)
    monkeypatch.setattr(sender, "simulate", lambda envelope: requests.append(envelope["run_id"]))
    shorts.ensure_schema(b.db)
    assert sender._booked(now) == [(b.due, OLD)]
    if problem == "warning":
        b.db.set_setting(rehearsal.FOUND + str(b.reel), json.dumps({"problem": "Fact check failed"}))
    if problem == "blocked":
        assert b.db.update_scheduled_post(b.reel, "blocked", expect="pending", owner=OLD,
                                          detail={"reasons": ["Fact check failed"]})
    before = _slots(b.db)
    plan = booked_version.replacement(b.db, OLD)
    assert plan
    if change == "during_upload":
        sender.upload(OLD, now)
        assert len(attempted) == 1 and attempted[0] and _slots(b.db) == before
        assert requests == [OLD] and b.db.get_run(OLD)["status"] == "scheduled"
    elif change in ("already_selected", "claim"):
        assert b.c.prepare_new_version(OLD, expected=plan) is None
        if change == "claim":
            assert not shorts._insert(b.db, OLD, "start", "stale", {}, at=now)
        else:
            assert sender.upload(OLD, now)["state"] == "busy"
        assert not requests and not prepared and not shorts.copies(b.db, OLD)
    else:
        assert sender.upload(OLD, now)["state"] == "held"
        assert not requests and prepared == [OLD] and len(shorts.copies(b.db, OLD)) == 1
        if change == "preflight":
            assert booked_version.replacement(b.db, OLD) == plan
            assert b.c.prepare_new_version(OLD, expected=plan) is None
        else:
            with b.db._conn() as conn:
                if change == "uncertain":
                    conn.execute("UPDATE short_uploads SET state='unconfirmed' WHERE run_id=?", (OLD,))
                else:
                    assert change in ("request_id", "video_id", "content")
                    conn.execute(f"UPDATE short_uploads SET {change}=? WHERE run_id=?", ("receipt", OLD))
            assert not booked_version.replacement(b.db, OLD)
            assert b.c.prepare_new_version(OLD, expected=plan) and _slots(b.db) == before


def _current_cut(b, owner):
    _start(b)
    if owner == NEW:
        _new_cut(b)
        b.c.schedule_run(NEW)
    else:
        b.db.update_run(NEW, "failed")
    assert b.db.booking_open(b.reel, owner=owner)


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("change", ["revision", "reset", "cancel", "move", "valid"])
def test_the_private_short_still_needs_the_same_approved_slot_after_preparation(booked, monkeypatch, owner, change):
    from contextlib import nullcontext

    from src import short_upload as shorts

    b = booked
    _current_cut(b, owner)
    now = b.due - timedelta(hours=1)
    prepared, requests = [], []
    monkeypatch.setattr(shorts, "switched_on", lambda: True)
    from src.publisher import MetaPublisher
    pub = MetaPublisher.__new__(MetaPublisher)
    monkeypatch.setattr(pub, "publishers", [], raising=False)
    monkeypatch.setattr(pub, "short_action", lambda *a: nullcontext(True))
    monkeypatch.setattr(pub, "voice_gate", lambda *a: {"blocked": False})

    def prepare(run):
        prepared.append(run)
        if change == "cancel":
            assert b.db.cancel_reel_bookings(run, "test")
        elif change == "move":
            assert b.db.update_scheduled_post(b.reel, "pending", due_at=(b.due + shorts.AHEAD).isoformat(),
                                              expect="pending", owner=run)
        else:
            _damage_approval(b.db, run, change)
        return {"run_id": run}

    sender = shorts.PrivateShorts(b.db, pub, prepare, lambda run: True)
    monkeypatch.setattr(sender, "simulate", lambda envelope: requests.append(envelope["run_id"]))
    assert sender._booked(now) == [(b.due, owner)]
    sender.upload(owner, now)
    assert prepared == [owner]
    assert requests == ([owner] if change == "valid" else [])
    if change != "valid":
        assert sender._booked(now) == []
        assert not shorts._insert(b.db, owner, "start", "new-copy", {}, at=now)
        assert not shorts.copies(b.db, owner)


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("kind", ["carousel", "tiktok"])
@pytest.mark.parametrize("change", ["revision", "reset", "missing", "unchanged"])
def test_an_attached_post_checks_the_current_approval_on_claim(booked, monkeypatch, owner, kind, change):
    from src import config
    b = booked
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    if kind == "tiktok":
        from src import publishable
        monkeypatch.setattr(publishable, "tiktok_caption", lambda db, run, meta: CAPTION)
        monkeypatch.setattr(publishable, "tiktok_card_privacy", lambda *a: config.TIKTOK_PRIVACY_LEVEL)
        b.db.add_scheduled_post(OLD, kind, (b.due + timedelta(hours=1)).isoformat(), [])
    _current_cut(b, owner)
    post = next(p for p in b.db.list_scheduled_posts() if p["kind"] == kind)
    assert post["run_id"] == owner
    _damage_approval(b.db, owner, change)
    with b.c._photo_claim(post) as claimed:
        assert bool(claimed) == (change == "unchanged")


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("change", ["missing", "empty", "revision"])
def test_a_lost_booking_decision_cannot_be_recreated_by_another_replacement(booked, owner, change):
    from src import booked_version as hold

    b = booked
    _current_cut(b, owner)
    assert hold.offer(b.db, owner)
    if change == "revision":
        _damage_approval(b.db, owner, change)
    elif change == "missing":
        with b.db._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key=?", (hold.DECISION + owner,))
    else:
        b.db.set_setting(hold.DECISION + owner, "")
    assert not hold.offer(b.db, owner)
    assert not b.db.claim_publication(owner, booking=b.reel, due=b.due.isoformat())


def test_the_approver_cannot_change_during_a_second_hold(booked):
    from src import booked_version as hold

    b = booked
    _current_cut(b, OLD)
    assert b.c.prepare_new_version(OLD) is None
    with b.db._conn() as conn:
        conn.execute("UPDATE approvals SET decided_by='other' WHERE run_id=?", (OLD,))
    assert not hold.unstarted(b.db, OLD)
    assert hold.paused(b.db, OLD)
    assert not b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())


@pytest.mark.parametrize("action", ["cancel", "change"])
def test_a_transferred_booking_requires_its_owner_even_when_the_slot_id_is_known(booked, action):
    b = booked
    _current_cut(b, NEW)
    if action == "cancel":
        assert not b.db.cancel_photo_booking(b.slides)
        assert b.db.cancel_photo_booking(b.slides, owner=NEW)
    else:
        assert not b.db.update_scheduled_post(b.slides, "cancelled", expect="waiting")
        assert b.db.update_scheduled_post(b.slides, "cancelled", expect="waiting", owner=NEW)


def test_a_second_replacement_interrupted_before_claim_recovers_its_own_parent(booked):
    from src import booked_version as hold

    b = booked
    _start(b)
    _new_cut(b, decision="regenerate")
    b.db.update_run(NEW, "regenerate")
    b.db.record_topic_status(TOPIC, "in_production", NEW)
    b.db.create_run("third", TOPIC, settings={"version-of:third": NEW, "run_mode:third": "live"})
    b.db.update_run("third", "failed")
    assert not hold.paused(b.db, OLD)
    assert b.db.get_run(OLD)["status"] == "scheduled"
    assert b.db.get_topic_by_id(TOPIC)["last_run_id"] == OLD
    assert b.db.booking_open(b.reel, owner=OLD)


def test_unqueue_of_a_second_replacement_does_not_offer_the_discarded_copy(booked):
    import json
    from src import control

    b = booked
    _start(b)
    _new_cut(b, decision="regenerate")
    b.db.update_run(NEW, "regenerate")
    b.db.set_setting(control.MANUAL_QUEUE_KEY, json.dumps([{"extra": ["--regenerate-from", NEW]}]))
    handler = control.make_command_handler(b.db, lambda: None, lambda: "")
    reply = handler("unqueue", b.db.run_key(NEW))
    assert "Posting" in str(reply) and "Make again" not in str(reply)
    assert b.db.booking_open(b.reel, owner=OLD)


def _damage_approval(db, owner, damage):
    if damage == "reset":
        db.reset_approval(owner)
    else:
        with db._conn() as conn:
            if damage == "missing":
                conn.execute("DELETE FROM approvals WHERE run_id=?", (owner,))
            if damage == "rejected":
                conn.execute("UPDATE approvals SET decision='rejected' WHERE run_id=?", (owner,))
            if damage == "revision":
                conn.execute("UPDATE approvals SET revision=revision+1 WHERE run_id=?", (owner,))


@pytest.mark.parametrize("damage", ["reset", "missing", "rejected", "revision", "cover", "unchanged"])
def test_book_again_rechecks_the_approval_after_building_the_envelope(booked, monkeypatch, damage):
    from src import booked_version as hold, telegram_state

    b = booked
    _start(b)
    with b.db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert hold.stopped(conn, NEW, (b.due + timedelta(hours=1)).isoformat())
    slot = b.due + timedelta(days=4)
    checks = []

    def build(*args, **kw):
        checks.append(OLD)
        _damage_approval(b.db, OLD, damage)

    def approval(db, run, *, require_approval=False):
        if damage == "cover" and checks and require_approval:
            return "The cover changed."
        return None

    monkeypatch.setattr(telegram_state, "publication_problem", approval)
    monkeypatch.setattr(b.c, "publisher", SimpleNamespace(build_envelope=build), raising=False)
    monkeypatch.setattr(b.c, "_reel_slot", lambda *a: slot)
    monkeypatch.setattr(b.c, "_booked_reel_days", lambda *a: set())
    monkeypatch.setattr(b.c, "_rebook_tiktok", lambda *a: [])
    b.c.move_post(b.reel)
    assert checks == [OLD]
    if damage == "unchanged":
        assert b.db.booking_open(b.reel, due=slot.isoformat())
    else:
        assert len(b.db.list_scheduled_posts(("blocked",))) == 2
        assert not b.db.update_scheduled_post(b.reel, "pending", due_at=slot.isoformat(), owner=OLD, expect="blocked")
        assert not b.db.claim_publication(OLD, booking=b.reel, due=slot.isoformat())


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("damage", ["reset", "missing", "rejected", "revision", "unchanged"])
def test_an_appointment_alone_cannot_authorize_an_upload_after_the_decision_changes(booked, owner, damage):
    b = booked
    _start(b)
    if owner == NEW:
        _new_cut(b)
        b.c.schedule_run(NEW)
    else:
        b.db.update_run(NEW, "failed")
    _damage_approval(b.db, owner, damage)
    assert b.db.claim_publication(owner, booking=b.reel, due=b.due.isoformat()) == (damage == "unchanged")


def test_the_actual_rehearsal_reaches_a_post_for_each_linked_slot_without_changing_the_original(booked, monkeypatch):
    from src import booked_version as hold, publishable

    b = booked
    _start(b)
    _new_cut(b, None)
    from src.publisher import MetaPublisher
    publisher = MetaPublisher.__new__(MetaPublisher)
    publisher.publishers = []
    monkeypatch.setattr(b.c, "publisher", publisher, raising=False)
    monkeypatch.setattr(publishable, "card_record", lambda *a, **kw: {"posting": "slot"})
    monkeypatch.setattr(publishable, "save_record", lambda *a, **kw: None)
    seen = []

    def final_check(twin, post, at):
        assert twin.db.db_path != b.db.db_path
        assert not hold.paused(twin.db, OLD) and hold.paused(b.db, OLD)
        seen.append((post["kind"], post["run_id"]))
        return rehearsal.Result(problem="An offline refusal")

    monkeypatch.setattr(rehearsal, "_run", final_check)
    assert set(rehearsal.before_review(b.c, NEW)) == {"reel", "carousel"}
    assert seen == [("reel", NEW), ("carousel", NEW)]
    assert not b.db.booking_open(b.reel)
    assert b.db.get_approval(NEW)["decision"] == "pending"


@pytest.mark.parametrize("decision", [None, "approved"])
def test_prospective_carousel_reaches_its_payload_check_with_the_hold_only_in_the_original(
        booked, monkeypatch, decision):
    from src import booked_version as hold, publishable
    from src.publisher import MetaPublisher

    b = booked
    _start(b)
    folder = _new_cut(b, decision)
    slides = sorted(map(str, (folder / "carousel").glob("*.jpg")))
    before = b.db.get_approval(NEW)
    slots = _slots(b.db)
    auth = [hold.DECISION + NEW, hold.BOUND + NEW, hold.HOLD + OLD, hold.SOURCE + NEW]
    markers = [b.db.get_setting(k) for k in auth]
    publisher = MetaPublisher.__new__(MetaPublisher)
    publisher.publishers = []
    monkeypatch.setattr(b.c, "publisher", publisher, raising=False)
    monkeypatch.setattr(publishable, "card_record", lambda *a, **kw: {"posting": "slot"})
    monkeypatch.setattr(publishable, "save_record", lambda *a, **kw: None)
    seen = []

    def drawn(twin, post, run):
        assert twin.db.db_path != b.db.db_path and run["run_id"] == NEW
        assert post["kind"] == "carousel"
        post["files"] = slides

    def validate(self, run, topic, kind, photos, caption, **kwargs):
        seen.append((run, topic, kind, photos, caption))
        raise ValueError("The trial request failed validation.")

    monkeypatch.setattr(main.PipelineCoordinator, "_carousel_refused", drawn)
    monkeypatch.setattr(main.PipelineCoordinator, "_carousel_repeat", lambda *a: "")
    monkeypatch.setattr(main.PipelineCoordinator, "_spacing_holds", lambda *a: False)
    monkeypatch.setattr(main.PipelineCoordinator, "_carousel_request", lambda *a: ("Example caption", ""))
    monkeypatch.setattr(MetaPublisher, "publish_photos", validate)
    verdict = rehearsal.before_review(b.c, NEW, ("carousel",))
    assert seen == [(NEW, TOPIC, "carousel", slides, "Example caption")] and len(slides) == 7
    assert "failed validation" in verdict["carousel"].problem
    assert _slots(b.db) == slots and b.db.get_approval(NEW) == before
    assert [b.db.get_setting(k) for k in auth] == markers
    assert hold.paused(b.db, OLD) and not b.db.booking_open(b.reel)


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("damage", ["none", "revision", "other_flow", "no_mark", "unknown_short", "unpublished"])
def test_after_a_reel_posts_only_its_marked_approved_version_can_catch_up_on_the_short(
        booked, monkeypatch, owner, damage):
    from contextlib import nullcontext

    from src import short_upload as shorts
    from src.publisher import MetaPublisher

    b = booked
    _current_cut(b, owner)
    monkeypatch.setattr(shorts, "switched_on", lambda: True)
    assert b.db.claim_publication(owner, booking=b.reel, due=b.due.isoformat())
    b.db.update_run(owner, "published")
    shorts.owe(b.db, owner, b.due)
    next_day = b.due + timedelta(days=1)
    pub = MetaPublisher.__new__(MetaPublisher)
    monkeypatch.setattr(pub, "publishers", [], raising=False)
    monkeypatch.setattr(pub, "short_action", lambda *a: nullcontext(True))
    monkeypatch.setattr(pub, "voice_gate", lambda *a: {"blocked": False})
    sent = []

    def prepare(run):
        if damage == "revision":
            _damage_approval(b.db, run, damage)
        elif damage == "other_flow":
            shorts.owe(b.db, run, b.due, flow="public")
        elif damage == "no_mark":
            b.db.set_setting(shorts.MARK_PREFIX + run, "")
        elif damage == "unknown_short":
            b.db.record_publication(TOPIC, run, shorts.SHORT_CHANNEL, "unknown", {})
        elif damage == "unpublished":
            b.db.update_run(owner, "publish_unknown")
        return {"run_id": run}

    private = shorts.PrivateShorts(b.db, pub, prepare, lambda run: True)
    monkeypatch.setattr(private, "simulate", lambda env: sent.append(env["run_id"]))
    private.upload(owner, next_day)
    assert sent == ([owner] if damage == "none" else [])
    assert bool(shorts._insert(b.db, owner, "start", "test-catch-up", {}, at=next_day)) == (damage == "none")


@pytest.mark.parametrize("owner", [OLD, NEW])
@pytest.mark.parametrize("change", ["before_choice", "before_visibility", "approval_lost", "new_receipt", "valid"])
def test_a_changed_booking_cannot_release_a_private_copy_without_the_same_approval(
        booked, monkeypatch, owner, change):
    from src import config, short_upload as shorts

    b = booked
    _current_cut(b, owner)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS_PRIVACY", "public")
    monkeypatch.setattr(shorts, "switched_on", lambda: True)
    shorts.ensure_schema(b.db)
    assert shorts._insert(b.db, owner, "start", "trial-copy", {}, at=b.due - timedelta(minutes=30))
    row = shorts.copies(b.db, owner)[0]
    assert shorts._move(b.db, row, "named", video_id="fixture")
    assert shorts._move(b.db, row, "shown_private")
    assert b.db.claim_publication(owner, booking=b.reel, due=b.due.isoformat())
    b.db.update_run(owner, "published")
    shorts.owe(b.db, owner, b.due)
    sender = shorts.PrivateShorts(b.db, SimpleNamespace(), lambda _: {}, lambda _: True)
    if change == "before_choice":
        _damage_approval(b.db, owner, "revision")
        assert not sender._choose(row, b.due, "")
        assert shorts.copies(b.db, owner)[0]["state"] == "private"
        return
    assert sender._choose(row, b.due, "")
    if change == "before_visibility":
        _damage_approval(b.db, owner, "revision")
    elif change == "approval_lost":
        _damage_approval(b.db, owner, "missing")
    elif change == "new_receipt":
        b.db.record_publication(TOPIC, owner, shorts.SHORT_CHANNEL, "unknown", {})
    asked = []

    class AtVisibility(Exception):
        pass

    def edit(video, target, *args):
        asked.append((video, target))
        raise AtVisibility

    monkeypatch.setattr(shorts, "YouTubeVideos", lambda *a: SimpleNamespace(make_public=edit))
    try:
        sender._make_public(None, row, "private", False, b.due)
    except AtVisibility:
        pass
    assert asked == ([("fixture", "public")] if change == "valid" else [])
    assert bool(shorts.copies(b.db, owner)[0]["detail"]["changed"]) == (change == "valid")


def test_an_old_rehearsal_that_finishes_after_the_transfer_cannot_stain_the_new_booking(booked, monkeypatch):
    b = booked
    post = next(p for p in b.db.list_scheduled_posts() if p["kind"] == "reel")

    def finish(*a, **kw):
        _start(b)
        _new_cut(b)
        b.c.schedule_run(NEW)
        return True

    monkeypatch.setattr(main, "_notice", finish)
    assert not rehearsal._file(b.c, post, b.due, rehearsal.Result(problem="An old problem"))
    assert not b.db.get_setting(rehearsal.FOUND + str(b.reel))
    assert b.db.booking_open(b.reel, owner=NEW)


@pytest.mark.parametrize("fault", ["lost slide", "swapped slide", "duplicate", "original", "title"])
def test_latest_media_and_ledger_are_rechecked_under_the_booking_lock(booked, fault, monkeypatch):
    from src import content_ledger as ledger
    from src.release import ReleaseBlocked

    b = booked
    _start(b)
    folder = _new_cut(b)
    existing = folder / "carousel" / "carousel_slide_01.jpg"
    altered = []

    def change(*args, **kwargs):
        if altered:
            return
        altered.append(True)
        if fault == "lost slide":
            existing.unlink()
        elif fault == "swapped slide":
            another = existing.with_name("carousel_slide_02.jpg")
            existing.write_bytes(another.read_bytes())
        elif fault == "duplicate":
            other = ledger.PostPlan(topic_id=TOPIC, kind="reel", run_id="another",
                                    platforms=["facebook"], caption=CAPTION)
            ledger.record(b.db, other, state="published")
        elif fault == "title":
            b.db.update_run(OLD, "regenerate", script_payload={"title": "An edit"})
        else:
            (b.root / OLD / "master.mp4").write_bytes(b"edited cut")

    monkeypatch.setattr(b.c, "_binding_problem", change)
    with pytest.raises(ReleaseBlocked):
        b.c.schedule_run(NEW)
    assert altered
    assert {p["run_id"] for p in b.db.list_scheduled_posts()} == {OLD}
