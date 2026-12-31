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
    slides = db.add_scheduled_post(OLD, "carousel", (due + timedelta(days=2)).isoformat(), ["old-slide.png"])
    return SimpleNamespace(c=c, db=db, due=due, reel=reel, slides=slides, root=tmp_path)


def _start(b):
    assert b.c.prepare_new_version(OLD) is None
    b.db.create_run(NEW, TOPIC, settings={f"version-of:{NEW}": OLD, f"run_mode:{NEW}": "live"})


def _slots(db):
    return [(p["id"], p["kind"], p["due_at"]) for p in db.list_scheduled_posts()]


def test_a_healthy_booking_can_request_a_replacement_and_failure_keeps_both_slots(booked):
    b = booked
    before = _slots(b.db)
    _start(b)
    assert not b.db.claim_publication(OLD, booking=b.reel, due=b.due.isoformat())
    b.db.update_run(NEW, "failed")
    assert b.db.get_run(OLD)["status"] == "scheduled" and _slots(b.db) == before
    assert all(post["run_id"] == OLD for post in b.db.list_scheduled_posts())
    assert not b.db.list_scheduled_posts(("cancelled",))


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


def _new_cut(b, decision: str | None = "approved", master=None, actor="operator"):
    from PIL import Image

    folder = b.root / NEW
    folder.mkdir()
    if not master:
        master = folder / "new-master.mp4"
        master.write_bytes(b"a different approved clip")
    deck = folder / "carousel"
    deck.mkdir()
    for n in range(1, 8):
        Image.new("RGB", (54, 96), (40, n * 20, 80)).save(deck / f"carousel_slide_{n:02d}.jpg")
    b.db.update_run(NEW, "pending_approval", master_video_path=master,
                    script_payload={"caption": CAPTION, "carousel_caption": "The unfinished monument in seven photos."})
    b.db.record_approval(NEW, TOPIC)
    if decision:
        assert b.db.update_approval_decision(NEW, decision, actor)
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
    if waiting:
        with b.db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status='waiting', due_at=NULL WHERE id=?", (b.slides,))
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
