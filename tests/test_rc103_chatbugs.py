"""rc103: the other faults of the bot chat found by the hunt of 28 December 2026, by what caused them: one number told
in two ways, a list that hides its most important line, a message that outlives its matter, a sentence that is not true
in every state, a job nobody hears of, and a page without its way out."""
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src import autopilot, config, control, daily_message, home_page, local_time, notice_conditions
from src import notifications as notes
from src import operator_jobs, posting_page, posting_view, queue_page, recovery, review_order, status_page, stock
from src import telegram_bot, telegram_ui, today, topic_intake
from src.review_state import State
from src.telegram_images import topic_ref
from tests import test_rc93_look as look93
from tests import test_rc102_chatbugs as bugs102

bench, db, still, clean_chat = look93.bench, look93.db, look93.still, look93.clean_chat
live, upload = look93.live, bugs102.upload
codes, a_review, sets = look93.codes, look93.a_review, look93.sets
poll, a_tap, wait_for, topic_of = bugs102.poll, bugs102.a_tap, bugs102.wait_for, bugs102.topic_of
NOW = datetime.now(UTC)


@pytest.fixture
def works(db, monkeypatch):
    """A bot that works by itself, all of whose topics have their pictures."""
    monkeypatch.setattr(topic_intake, "pictures", lambda tid, a=None: topic_intake.Intake(topic_intake.IN, 9, 9))
    db.set_setting(autopilot.LIVE, "1")
    return db


@pytest.fixture
def due_today(db, monkeypatch):
    """A daily run that was due an hour ago."""
    monkeypatch.setattr(today, "due_time", lambda db, now: datetime.fromtimestamp(now, UTC) - timedelta(hours=1))
    return db


def book(db, n, days, kind="reel", status="pending"):
    """look93.book under the run's name run_<n>; returns the booking."""
    if not db.get_run(f"run_{n}"):
        db.create_run(f"run_{n}", topic_of(db, n))
        db.update_run(f"run_{n}", "scheduled", script_payload={"title": f"Episode {n}"})
    pid = db.add_scheduled_post(f"run_{n}", kind, (NOW + timedelta(days=days)).isoformat(), [])
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = ? WHERE id = ?", (status, pid))
    return pid


def run(db, n, status, topic=0, **fields):
    db.create_run(f"run_{n}", topic_of(db, topic))
    db.update_run(f"run_{n}", status, **{"script_payload": {"title": f"Episode {n}"}, **fields})
    return f"run_{n}"


def aged(db, run_id, hours):
    at = (NOW - timedelta(hours=hours)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (at, at, run_id))


def not_yours(monkeypatch, *runs):
    found = State("new", "its file is gone", "Make a new version.")
    assert not found.yours
    monkeypatch.setattr("src.review_state.state", lambda db, run_id: found if run_id in runs else State())


def handler(db, **kw):
    return control.make_command_handler(db, lambda: None, lambda *a, **k: notes.Outcome("Started.", done=True), **kw)


# ------------------------------------------------------------------ a. one source for a number
def test_a_review_that_closed_undecided_waits_on_no_page(db):
    a_review(db)
    db.mark_review_stale("run_0")
    said = today.video(db).line
    assert "closed undecided" in said and "waits for you" not in said
    assert "closed undecided" in " ".join(daily_message.made(db, datetime.now(UTC)))
    a_review(db, 1)   # it hides no other video of the day
    assert "waits for you" in today.video(db).line


def test_all_figures_counts_the_reviews_as_home_does(db, monkeypatch):
    for n in range(3):
        a_review(db, n)
    not_yours(monkeypatch, "run_2", "run_1")
    said = control.status_text(db, None)
    assert "Waiting for your review: 1 · 2 more cannot be approved" in said
    assert said.index("Episode 0") < said.index("Episode 2")   # the one that is yours leads


def test_all_figures_and_next_name_no_topic_a_run_would_not_take(db, monkeypatch):
    sets(monkeypatch, db)   # no topic has its pictures
    monkeypatch.setattr(control, "_counted", lambda *a, **k: False)
    assert "Next topic: none is ready" in control.status_text(db, None)
    assert "none is ready" in handler(db)("next", "")[0]


def test_homes_review_button_opens_the_one_that_is_yours(db, monkeypatch):
    a_review(db, 0)
    a_review(db, 1)
    not_yours(monkeypatch, "run_1")   # the newest
    button, said = home_page._review_button(db)
    # rc104: named, with its number, and the newer one it passed over is said
    assert button == {"text": f"🎬 Open 2 · {db.run_name('run_0')}", "callback_data": f"rvshow:{db.run_key('run_0')}"}
    assert said == f"🚫 Newer: 1 · {db.run_name('run_1')} cannot be approved: needs a new version"
    not_yours(monkeypatch, "run_0", "run_1")
    assert home_page._review_button(db) == (None, "")


def test_the_days_message_counts_the_topics_a_run_can_take_now(works, monkeypatch):
    monkeypatch.setattr("src.cadence.ready_topics", lambda db, *a: (8, 0))
    monkeypatch.setattr("src.cadence.spaced_topics", lambda db, *a: 5)
    assert "3 topics ready to be made, 5 more wait for a clear day" in daily_message.text(works)


def test_the_stock_names_what_it_counts(works, monkeypatch):
    a_review(works)
    monkeypatch.setattr(stock, "hold", lambda db, run_id: "Its caption is too long")
    said = stock.line(works)
    assert "0 can be approved now" in said and "1 more after a step of yours" in said and "wait for you" not in said


def test_a_run_that_waited_for_wikipedia_is_no_run_that_failed(db):
    run(db, 0, "waiting_research")
    run(db, 1, "pending_approval", 1)
    assert "1 of 1 runs" in status_page._week(db)


def test_a_booking_you_cancelled_makes_no_test_of_a_real_video(db, live):
    book(db, 0, 1)
    db.update_run("run_0", "scheduled")
    assert db.cancel_reel_bookings("run_0")
    assert db.get_run("run_0")["status"] == "simulated" and db.cancelled_booking("run_0")
    assert "its booking was cancelled" in today.video(db).line and "dry run" not in today.video(db).line
    assert "a test" not in " ".join(daily_message.made(db, datetime.now(UTC)))
    db.set_setting("run_mode:run_0", "dry_run")
    assert not db.cancelled_booking("run_0") and "dry run" in today.video(db).line


def test_a_held_post_whose_message_you_dismissed_is_still_told_on_home(db, live, monkeypatch):
    monkeypatch.setattr(today, "not_in_order", lambda *a: "")
    pid = book(db, 0, 1, status="blocked")
    item = notes.post(db, notes.NEEDS, f"post-held:{pid}", "Reel not posted", "x", run="run_0")
    assert "held post" not in "\n".join(home_page.posts(db))   # the card says it
    notes.close(db, item["id"], notes.DISMISSED)
    assert "1 held post: see Posting" in "\n".join(home_page.posts(db))
    assert "Nothing needs you" not in home_page.needs(db)


# ------------------------------------------------------------------ b. a list never hides its most important line
def test_all_figures_lists_the_next_post_first(db, live, monkeypatch):
    for n in range(7):
        book(db, n, n + 2)
    pid = book(db, 7, 0, "carousel", "waiting")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET due_at = NULL WHERE id = ?", (pid,))
    outlook = {**posting_view.carousel_outlook(db), "plan": {pid: NOW + timedelta(hours=5)}}
    monkeypatch.setattr(posting_view, "carousel_outlook", lambda *a, **k: outlook)
    monkeypatch.setattr(posting_view, "spacing_wait", lambda *a, **k: None)
    said = control.status_text(db, None).partition("Upcoming posts:")[2]
    assert said.lstrip("\n").splitlines()[0].strip().startswith("◦ Carousel") and "…and 2 more in Posting" in said


def test_lately_has_the_post_that_went_out_last(db, live):
    for n in range(4):
        pid = book(db, n, -1, status="published")
        at = NOW - timedelta(hours=2 if n == 0 else 24 * (5 - n))   # the first one booked went out last
        db.update_scheduled_post(pid, "published", detail={"posted_at": at.isoformat()})
    lately = posting_page.panel(db)[0].partition("<b>Lately</b>")[2].strip().splitlines()
    assert "Place 1" in lately[0] or "Episode 0" in lately[0]
    assert posting_page.runs_shown(db)[0] == db.list_scheduled_posts(("published",))[0]["run_id"]


def test_and_more_opens_the_week_that_has_them(db, live, monkeypatch):
    monkeypatch.setattr(posting_page, "LATER", 3)
    for n in range(9):
        book(db, n, n + 1)
    text, rows = posting_page.panel(db)
    [week] = [c for c in codes(rows) if c.startswith("cslots:")]
    cut = local_time.local(NOW + timedelta(days=5)).date() - local_time.local(NOW).date()
    assert "more: The week" in text and week in (f"cslots:{cut.days // 7 or ''}", "cslots:", "cslots:1")
    assert posting_page._week_of(NOW + timedelta(days=16)) == 2 and posting_page._week_of(None) is None
    assert posting_page._week_of(NOW + timedelta(days=40)) is None


def test_a_later_video_never_hides_the_new_version_that_did_not_start(db):
    run(db, 0, "regenerate", 0, master_video_path="x.mp4")
    run(db, 1, "published", 1, master_video_path="x.mp4")
    aged(db, "run_1", 60)
    with db._conn() as conn:   # made before, sent back an hour ago
        conn.execute("UPDATE runs SET created_at = ? WHERE run_id = 'run_0'", ((NOW - timedelta(days=4)).isoformat(),))
    for n in range(2, 14):
        run(db, n, "failed", n % 10 + 2)
    assert "run_0" in {r["run_id"] for r in control.rerenderable_runs(db)}
    run(db, 20, "published", 0, master_video_path="x.mp4")   # its topic was made again, untouched since
    aged(db, "run_20", 60)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ? WHERE run_id = 'run_20'", ((NOW - timedelta(days=3)).isoformat(),))
    assert "run_0" not in {r["run_id"] for r in control.rerenderable_runs(db)}


def test_the_voices_fault_is_never_cut_from_status(db, monkeypatch):
    monkeypatch.setattr(control, "wrong_lines", lambda db: ["no video", *(f"⚠️ fault {n}" for n in range(6))])
    monkeypatch.setattr(today, "not_in_order", lambda *a: "no video")
    said = status_page.text(db, voice=["🚨 the licence ends"])
    assert "🚨 the licence ends" in said and said.index("no video") < said.index("🚨")


def test_history_has_every_video_with_its_real_number(db):
    for n in range(30):
        run(db, n, "published", n % 12)
    run(db, 30, "scheduled")
    text, rows = control.review_history(db)
    assert "31 approved" in text and "page 1 of 7" in text and "Episode 30" in text
    assert control.review_history(db, 6)[1]


def test_the_whole_queue_says_which_topics_have_no_button(db, monkeypatch, tmp_path):
    many = [{"id": f"t{n}", "title": f"T {n}", "status": "queued", "priority": 0} for n in range(100)]
    monkeypatch.setattr(queue_page, "_screen", lambda db, a=None: ({t["id"]: n for n, t in enumerate(many, 1)}, many,
                                                                   None, {}))
    text, rows = queue_page.page(db, tmp_path, None, show_all=True)
    assert "Buttons for the first 80" in text and "qpage:0" in codes(rows)


def test_why_the_day_has_no_video_is_not_lost_behind_forty_pages(due_today):
    db = due_today
    operator_jobs.record_not_started(db, "Daily run", "skipped: No topic is ready.")
    jobs = operator_jobs.Jobs(db)
    for n in range(210):
        jobs._save({"id": f"p{n:03d}", "title": "Status", "resource": "cstat:", "state": "completed"})
    assert "No topic is ready" in today.video(db).line


# ------------------------------------------------------------------ c. a message ends with its matter, and rings once
def test_a_dismissed_matter_stays_dismissed_until_it_is_over(db):
    def stop(now):
        return notes.post(db, notes.NEEDS, autopilot.STOP_KEY, "No extra run starts", "x", matter="crash", now=now)
    now = time.time()
    notes.close(db, stop(now)["id"], notes.DISMISSED, now)
    for hours in range(1, 30):   # asked again all day and night
        assert not stop(now + hours * 3600)["push"]
    notes.resolve(db, autopilot.STOP_KEY)   # it ended: the next one is news
    assert stop(now + 31 * 3600)["push"]


def test_the_new_version_that_did_not_start_rings_once(db, monkeypatch):
    run(db, 0, "regenerate", 0, master_video_path="x.mp4")
    monkeypatch.setattr(control, "regeneration_starting", lambda *a: False)
    notice_conditions.sync(db)
    key = notice_conditions.PREFIX + "late:run_0"
    first = notes.open_item(db, key)
    assert first["push_pending"]
    notes.clear_pushes(db, [first["id"]])
    run(db, 1, "producing", 1)
    active = {"run_id": "run_1"}
    monkeypatch.setattr(db, "get_active_progress", lambda: active)
    notice_conditions.sync(db)
    assert notes.open_item(db, key)["id"] == first["id"]
    monkeypatch.setattr(db, "get_active_progress", lambda: None)
    db.update_run("run_1", "failed")
    notice_conditions.sync(db)
    assert notes.open_item(db, key)["id"] == first["id"] and not notes.open_item(db, key)["push_pending"]


def test_the_version_being_made_did_not_fail_to_start(db, monkeypatch):
    key = notice_conditions.PREFIX + "late:run_0"
    run(db, 0, "regenerate", 0, master_video_path="x.mp4")
    monkeypatch.setattr(control, "regeneration_starting", lambda *a: False)
    notice_conditions.sync(db)
    assert notes.has_open(db, key)
    run(db, 1, "producing", 0)
    monkeypatch.setattr(db, "get_active_progress", lambda: {"run_id": "run_1"})
    notice_conditions.sync(db)
    assert not notes.has_open(db, key)


def test_a_rehearsals_word_ends_when_its_post_is_out(db, live):
    pid = book(db, 0, 1)
    notes.post(db, notes.NEEDS, f"rehearsal:{pid}", "Would not post", "x", run="run_0")
    notice_conditions.resolve_events(db)
    assert notes.has_open(db, f"rehearsal:{pid}")
    db.update_scheduled_post(pid, "published")
    notice_conditions.resolve_events(db)
    assert not notes.has_open(db, f"rehearsal:{pid}")


@pytest.mark.parametrize("key", ["rerender-refused", "fact-starved:run_0"])
def test_a_start_that_failed_is_over_when_a_run_began(db, key):
    run(db, 0, "failed")
    aged(db, "run_0", 5)
    notes.post(db, notes.NEEDS, key, "The run did not start", "x", now=time.time() - 60)
    notice_conditions.resolve_events(db)
    assert notes.has_open(db, key)
    run(db, 1, "producing", 1)
    notice_conditions.resolve_events(db)
    assert not notes.has_open(db, key)


def test_a_second_check_is_over_when_all_of_its_run_is_out(db, live):
    pid = book(db, 0, 1, "carousel")
    db.update_run("run_0", "published")
    notes.post(db, notes.NEEDS, "second-check:run_0", "Second check", "x", run="run_0")
    notice_conditions.resolve_events(db)
    assert notes.has_open(db, "second-check:run_0")   # its carousel is still held by it
    db.update_scheduled_post(pid, "published")
    notice_conditions.resolve_events(db)
    assert not notes.has_open(db, "second-check:run_0")


def test_a_broken_account_is_one_thing(db):
    notes.post(db, notes.NEEDS, "accounts", "Publishing accounts", "x")   # as an earlier version wrote it
    notice_conditions.resolve_events(db)
    assert not notes.has_open(db, "accounts")
    source = (config.BASE_DIR / "main.py").read_text(encoding="utf-8")
    assert 'key="accounts"' not in source


@pytest.mark.parametrize("key", ["ledger-error:r1", "credits-page:r1"])
def test_what_needs_nothing_waits_without_a_ring(db, key):
    item = notes.post(db, notes.NEEDS, key, "Nothing is held", "x")
    assert not item["push"] and notes.open_item(db, key)["section"] == notes.INFO


def test_a_moved_slot_rings_once_and_needs_nothing(bench, live, monkeypatch):
    """The poster itself moves the Reel (main._reschedule): held first, then only late."""
    import main
    db, slot = bench.db, NOW + timedelta(days=2)
    pid = book(db, 0, -1)
    c = object.__new__(main.PipelineCoordinator)
    c.db, c._alert = db, bench.bot.notify
    monkeypatch.setattr(c, "_booked_reel_days", lambda *a, **k: set(), raising=False)
    monkeypatch.setattr(c, "_reel_slot", lambda *a, **k: slot, raising=False)

    def move():
        post = next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == pid)
        c._reschedule(post, db.get_run("run_0"), NOW)
    before = notes.need_you(db)
    db.update_scheduled_post(pid, "pending", detail={"held": "its licence is not checked"})
    move()
    assert notes.open_item(db, f"missed:{pid}")["section"] == notes.NEEDS   # held: yours to look at
    db.update_scheduled_post(pid, "pending", due_at=(NOW - timedelta(days=1)).isoformat(), detail={})
    move()
    item = notes.open_item(db, f"slot-moved:{pid}")
    assert item["section"] == notes.INFO and item["push_pending"] and "nothing to do" in item["body"]
    assert not notes.has_open(db, f"missed:{pid}") and notes.need_you(db) == before
    assert db.list_scheduled_posts(("pending",))[0]["due_at"] == slot.isoformat()


def test_the_disks_free_space_is_no_new_matter():
    import inspect

    import main
    source = inspect.getsource(main.PipelineCoordinator.run_cycle)
    assert "_day_matter(checks)" in source and "checks = [k for k, v in" in source


def test_approved_names_the_time_its_reel_has_now(bench, live):
    db, panel = bench.db, bench.bot.review
    pid = book(db, 0, 3)
    db.update_run("run_0", "scheduled")
    panel.booked("run_0")
    before = notes.open_item(db, "posted:run_0")["body"]
    db.update_scheduled_post(pid, "pending", due_at=(NOW + timedelta(days=5)).isoformat())
    panel.tick()
    after = notes.open_item(db, "posted:run_0")["body"]
    assert after != before and after.startswith("Posts ")
    db.update_scheduled_post(pid, "cancelled")
    panel.tick()
    assert not notes.has_open(db, "posted:run_0")


def test_an_undo_days_ahead_says_its_day(bench, live):
    a_review(bench.db)
    bench.db.update_approval_decision("run_0", "approved", decided_by="you")
    book(bench.db, 0, 4)
    bench.bot.review.booked("run_0")
    until = bench.bot.review.undo_until("run_0")
    assert f"Undo until {local_time.show(until, '%a %H:%M')}" in notes.open_item(bench.db, "posted:run_0")["body"]


@pytest.mark.parametrize("finding,head", [
    ({"group": "Graph API v26.0", "item": "Graph API v26.0", "unknown": ""}, "interface version ends soon"),
    ({"group": "the Page token", "item": "t", "unknown": "no answer"}, "could not be read"),
    ({"group": "the Page token", "item": "t", "unknown": ""}, "sign-in ends soon")])
def test_what_ends_at_facebook_is_named_and_what_stops_is_true(monkeypatch, finding, head):
    from src import graph_watch
    assert head in graph_watch._words([finding])[0]
    monkeypatch.setattr(config, "META_DIRECT_FALLBACK", False)
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "a-real-looking-key")
    assert "Posts go on through Upload-Post" in graph_watch._stops()


def test_a_second_tap_on_dismiss_leaves_the_next_message(still):
    ids = [notes.post(still.db, notes.NEEDS, f"fail:x{n}", f"Failure {n}", "x")["id"] for n in range(2)]
    named = still.bot._named_action
    assert named(f"n:{ids[0]}:x") in telegram_ui.HELD_BACK and named(f"n:{ids[0]}:l1") in telegram_ui.HELD_BACK
    assert named(f"n:{ids[0]}") not in telegram_ui.HELD_BACK and named(f"n:{ids[0]}:l") not in telegram_ui.HELD_BACK


# ------------------------------------------------------------------ d. true in every state
def test_after_resume_no_page_asks_you_to_resume(due_today):
    db = due_today
    for reason in ("skipped: production is paused. Send /resume to re-enable.",   # written before rc103
                   "skipped: everything was paused when it was due."):
        operator_jobs.record_not_started(db, "Daily run", reason)
        said = today.video(db).line
        assert "Everything was paused when it was due" in said and "/resume" not in said


def test_a_day_that_rested_says_the_stock_as_it_is_now(due_today, monkeypatch):
    db = due_today
    db.set_setting(autopilot.LIVE, "1")
    db.set_setting(autopilot.LOG, json.dumps({**autopilot.day(db, datetime.now(UTC)), "full": 3}))
    stock.set_target(db, "3")
    ahead = [3]
    monkeypatch.setattr(stock, "count", lambda db: ahead[0])
    assert "3 finished videos are ahead" in today.video(db).line
    ahead[0] = 1
    assert "rested" in today.video(db).line and "3" not in today.video(db).line
    run(db, 0, "failed")
    assert "rested" in today.video(db).line  # a failed manual run cannot replace the reason
    autopilot.started(db, datetime.now(UTC), "daily", "run_0")
    assert "stopped before it was finished" in today.video(db).line


def test_why_no_other_run_starts_is_said(due_today, monkeypatch):
    db, now = due_today, datetime.now(UTC)
    db.set_setting(autopilot.LIVE, "1")
    run(db, 0, "cancelled")
    autopilot.started(db, now, "daily", "run_0")
    autopilot.looked(db, now, "you cancelled today's run")
    assert "you cancelled today" in autopilot.line(db, now) and "you cancelled today" in autopilot.screen(db, now)[0]
    assert "you cancelled today" in today.video(db).line
    autopilot.looked(db, now, "today has its video")   # the plan itself is no news
    assert autopilot.holds_back(db, now) == ""
    autopilot.looked(db, now - timedelta(days=1), "you cancelled today's run")
    assert autopilot.holds_back(db, now) == ""


def test_move_to_the_front_promises_only_what_comes(works, monkeypatch, tmp_path):
    t = works.list_all_topics()[4]
    monkeypatch.setattr(control, "_counted", lambda *a, **k: True)
    monkeypatch.setattr(topic_intake, "state", lambda t, *a, **k: topic_intake.Intake(topic_intake.IN, 9, 9))
    ref = topic_ref(t["id"])
    monkeypatch.setattr(works, "topic_holds", lambda lasting=False: {t["id"]: "Held: its review waits"})
    said = queue_page.act(works, tmp_path, "v2.front", ref, None)[0]
    assert "On hold: its review waits" in said and "The next video: <b>Place 5" not in said
    monkeypatch.setattr(works, "topic_holds", lambda lasting=False: {})
    monkeypatch.setattr(control, "next_made", lambda db, a=None: (t, None))
    assert "The next video" in queue_page.act(works, tmp_path, "v2.front", ref, None)[0]
    monkeypatch.setattr(control, "next_made", lambda db, a=None: (None, None))
    monkeypatch.setattr(topic_intake, "state", lambda t, *a, **k: topic_intake.Intake(
        topic_intake.MISSED, 9, 9, "No arch"))
    said = queue_page.act(works, tmp_path, "v2.front", ref, None)[0]
    assert "still not made by itself" in said and "next run" not in said.partition("Moved")[2].partition("\n\n")[0]


def test_a_topic_whose_run_just_crashed_waits_its_day_also_at_the_front(works):
    tid = topic_of(works, 5)
    works.bump_topic(tid)
    due = (datetime.now(UTC) + timedelta(hours=20)).isoformat()
    works.set_setting(recovery.PREFIX + tid, json.dumps({"run": "r", "at": "", "cause": recovery.CRASH, "n": 1,
                                                         "state": recovery.AGAIN, "due": due}))
    ranked = works.ranked_topics()
    states = {t["id"]: topic_intake.Intake(topic_intake.IN, 9, 9) for t in ranked}
    assert topic_intake.in_order(ranked, states)[-1]["id"] == tid
    recovery.wanted_now(works, tid)   # you moved it there after the crash: a new wish
    assert topic_intake.in_order(works.ranked_topics(), states)[0]["id"] == tid
    assert recovery.record(works, tid)["n"] == 1   # what failed stays counted


@pytest.mark.parametrize("noted", [True, False])
def test_the_page_of_a_topic_that_rests_says_so_and_ends_it(works, monkeypatch, tmp_path, noted):
    monkeypatch.setattr(control, "render_blocker", lambda *a, **k: "")
    # The version that runs is known and older than the crash, in every checkout: a crash from before it is parked
    # for the next version and rests no day (rc98), and a first look that only then met the version read it so.
    monkeypatch.setattr("src.release_info.release_label", lambda *a: "v103")
    recovery.release_seen(works, NOW - timedelta(days=30))
    tid = topic_of(works, 2)
    works.bump_topic(tid)
    run(works, 5, "failed", topic=2, error="WorkerCrash: the worker process crashed")
    works.record_topic_status(tid, "queued", run_id="run_5")
    monkeypatch.setattr(recovery, "cause_of", lambda db, run: recovery.CRASH)
    ref = topic_ref(tid)
    if noted:
        recovery.sweep(works)
        text, rows = queue_page.topic_page(works, tmp_path, ref, None)
        until = local_time.show(recovery.rest_until(works, tid)[0].timestamp(), "%a %d %b %H:%M %Z")
        assert f"go first until {until}: the run crashed" in text and "moved to the front" not in text
        assert f"v2.front:{ref}" in codes(rows)
    queue_page.act(works, tmp_path, "v2.front", ref, None)
    recovery.sweep(works)   # the bot's next look changes nothing of your wish
    assert recovery.rest_until(works, tid) is None and works.ranked_topics()[0]["id"] == tid
    assert recovery.record(works, tid)["n"] == 1   # the failure stays counted
    text, rows = queue_page.topic_page(works, tmp_path, ref, None)
    assert "moved to the front" in text and "go first until" not in text and f"v2.front:{ref}" not in codes(rows)


def test_a_topic_whose_pictures_are_ready_is_not_stuck(works):
    tid = topic_of(works)
    row = {"run": "r", "at": datetime.now(UTC).isoformat(), "cause": recovery.PICTURES, "n": 1, "state": recovery.BACK,
           "due": ""}
    works.set_setting(recovery.PREFIX + tid, json.dumps(row))
    assert not [x for x in daily_message.stuck(works, datetime.now(UTC)) if "pictures" in x]
    assert "are ready" in recovery.words(works, tid) and recovery.record(works, tid) == row


def test_after_three_outages_one_instruction_stands():
    said = notes.outage_body("Gemini was unavailable", False, capped=True, again="The bot tries it again by itself.")
    assert "put it back in the queue" not in said and "tries it again by itself" in said
    assert "put it back in the queue" in notes.outage_body("Gemini was unavailable", False, capped=True)


def test_a_review_that_is_renewed_names_no_deadline(works, monkeypatch):
    a_review(works)
    with works._conn() as conn:
        conn.execute("UPDATE approvals SET expires_at = ?", (time.time() + 7200,))
    monkeypatch.setattr(stock, "target", lambda db: 3)
    assert review_order.reviews(works)[0].closes is None and review_order.stays_open(works, "run_0")
    monkeypatch.setattr(stock, "target", lambda db: 0)
    assert review_order.reviews(works)[0].closes


def test_the_bots_look_is_not_promised_for_tonight():
    assert "tonight" not in queue_page.WAITS[queue_page.TONIGHT]
    assert "onight" not in queue_page.short_state(
        "x", topic_intake.Intake(topic_intake.APPROVE, 9, 9), "", None, queue_page.TONIGHT)


def test_wikimedias_pause_is_said_in_your_time(works, monkeypatch):
    from src import asset_pipeline, day_worker
    until = datetime(2030, 1, 5, 21, 10, tzinfo=UTC)
    monkeypatch.setattr(asset_pipeline, "rate_limit_hold", lambda: until)
    monkeypatch.setattr("src.idea_pool._goes_first", lambda *a: "")
    monkeypatch.setattr(day_worker, "_other_work", lambda *a: False)
    monkeypatch.setattr(day_worker, "today", lambda *a: {"usd": 0})
    said = day_worker.held(works)
    assert local_time.until_words(until) in said and "21:10 UTC" not in said


def test_the_week_lists_a_late_post_under_your_day(db, live, monkeypatch):
    from zoneinfo import ZoneInfo

    from src import post_schedule
    zone = ZoneInfo("America/Denver")   # two hours behind the audience
    monkeypatch.setattr(local_time, "zone", lambda: zone)
    day = (datetime.now(zone) + timedelta(days=2)).date()
    late = datetime(day.year, day.month, day.day, 23, 30, tzinfo=zone)
    assert late.astimezone(post_schedule.tz()).date() > day   # the audience's next day
    pid = book(db, 0, 2)
    db.update_scheduled_post(pid, "pending", due_at=late.astimezone(UTC).isoformat())
    part = next(p for p in posting_view.slots_screen(db)[0].split("\n\n") if "Place 1" in p or "Episode 0" in p)
    assert part.startswith(f"<b>{day:%a %d %b}</b>")


def test_no_message_sends_you_to_a_terminal_or_a_settings_file(db, monkeypatch):
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'archived'")
    from src.db import QueueEmpty
    with pytest.raises(QueueEmpty) as e:
        db.ranked_topics()
    assert "python" not in str(e.value) and "Tap Ideas" in str(e.value)
    source = (config.BASE_DIR / "main.py").read_text(encoding="utf-8")
    for words in ("see `python main.py", "in production's .env", "(the daemon was off", "Fix AZURE_SPEECH_KEY"):
        assert words not in source


def test_a_day_for_instagram_only_is_said_without_a_setting(monkeypatch):
    from src import post_schedule
    monkeypatch.setattr(post_schedule, "feed_posts_on", lambda db: False)
    monkeypatch.setattr(post_schedule, "carousel_platforms", lambda *a: ("instagram",))
    assert posting_view.instagram_why(None, NOW).endswith("is a day for Instagram only")


def test_cancelling_a_run_says_what_becomes_of_its_topic(db):
    run(db, 0, "producing")
    h = handler(db)
    asked, _ = h("runstop", db.run_key("run_0"))
    done, _ = h("runstopok", db.run_key("run_0"))
    assert "topic is set aside" in asked and "Set aside" in done and "stage" not in asked + done


@pytest.mark.parametrize("when", ["to come", "to come, stock full", "waits", "had its turn", "paused", "of yesterday",
                                  "no daily run"])
def test_cancelling_a_run_says_what_still_starts_today(db, monkeypatch, when):
    db.set_setting(autopilot.LIVE, "1")
    noon = local_time.local().replace(hour=12, minute=0, second=0, microsecond=0)
    begun = noon - timedelta(hours=2)
    now = noon - timedelta(hours=1) if when.startswith("to come") else noon + timedelta(hours=1)
    monkeypatch.setattr(today, "due_time", lambda db, now: None if when == "no daily run" else noon)
    monkeypatch.setattr(stock, "full", lambda db: when.endswith("stock full"))
    run(db, 0, "producing")
    at = begun - timedelta(days=1) if when == "of yesterday" else begun
    if when == "had its turn":
        autopilot.started(db, noon.astimezone(UTC), "daily", "run_0")
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?", (at.astimezone(UTC).isoformat(),))
    if when == "waits":
        today.wait(db, noon)
    if when == "paused":
        db.set_setting(control.PAUSED_KEY, "true")
    real = autopilot.after_cancel
    monkeypatch.setattr(autopilot, "after_cancel", lambda db, run_id: real(db, run_id, now.astimezone(UTC)))
    said = handler(db)("runstop", db.run_key("run_0"))[0]
    time_ = f"still starts at {local_time.show(noon, '%H:%M %Z')}"
    assert {"to come": f"{time_}.", "to come, stock full": f"{time_} unless enough", "waits": "starts after it",
            "had its turn": "no other video is started by itself today", "paused": "until you resume",
            "of yesterday": "until you put it back in the queue.\n",
            "no daily run": "until you put it back in the queue.\n"}[when] in said
    assert ("no other video" in said.lower()) is (when in ("had its turn", "paused"))


def test_a_post_of_a_date_has_its_name(db):
    assert db.run_name("today-1992-11-16") == "Today in history: 16 Nov 1992"
    assert db.run_name_within("today-1992-11-16", 20) == "16 Nov 1992"


def test_audience_compares_videos_at_one_age():
    def video(**views):
        return {"channels": {"ig": {age: {"views": v, "measured": True} for age, v in views.items()}}}
    assert control._video_totals(video(**{"1d": 700}), control.SAME_AGE) == (None, None)
    assert control._video_totals(video(**{"7d": 900, "28d": 5000}), control.SAME_AGE)[0] == 900


# ------------------------------------------------------------------ e. jobs
@pytest.fixture
def busy(bench):
    """The bot with its own threads; `hold(resource)` starts a long job."""
    del bench.bot._queue_navigation
    bench.go = threading.Event()
    bench.said = []
    answer = bench.bot._answer_callback
    bench.bot._answer_callback = lambda cq, text="", *a, **k: bench.said.append(text) or answer(cq, text, *a, **k)
    bench.page = threading.Event()
    bench.page.set()

    def command(name, args):
        if name == "cstat":
            assert bench.page.wait(30)
        return f"PAGE {name}", [[telegram_ui.HOME]]
    bench.handler = bench.bot.command_handler = command
    bench.hold = lambda resource: bench.bot.jobs.submit(
        bench.bot._background(), "Fetching images", lambda: bench.go.wait(30), lambda job, r: True, resource=resource)
    yield bench
    bench.go.set()
    bench.page.set()
    bench.bot.drain()


def test_a_long_job_stays_in_jobs_with_its_cancel(busy):
    job = busy.hold("fetchimages:x")
    for n in range(12):
        busy.bot.jobs._save({"id": f"q{n}", "title": "Status", "resource": "cstat:", "state": "completed"})
    text, rows = busy.bot.jobs_view()
    assert f"jobcancel:{job}" in codes(rows) and "Nothing is running" not in text
    assert "Status" not in text   # a page that opened is no work done


def test_status_opens_while_two_long_jobs_run(busy):
    busy.hold("fetchimages:x")
    busy.hold("fetchimages:y")
    poll(busy.bot, a_tap(busy, "cstat:"))
    wait_for(lambda: "PAGE cstat" in busy.text())
    assert not busy.go.is_set()


def test_a_double_tap_on_status_still_opens_it(busy):
    busy.page.clear()
    poll(busy.bot, a_tap(busy, "cstat:"))
    wait_for(lambda: busy.bot.jobs.working_on("cstat:"))
    poll(busy.bot, a_tap(busy, "cstat:"))
    assert telegram_bot.STILL_LOADING in busy.said
    busy.page.set()
    wait_for(lambda: "PAGE cstat" in busy.text())
    assert "already running" not in busy.text()


def test_a_page_you_left_while_it_loaded_leaves_no_message(busy):
    busy.page.clear()
    poll(busy.bot, a_tap(busy, "cstat:"))
    wait_for(lambda: busy.bot.jobs.working_on("cstat:"))
    poll(busy.bot, a_tap(busy, "cposts:"))
    wait_for(lambda: "PAGE cposts" in busy.text())
    busy.page.set()
    wait_for(lambda: not busy.bot.jobs.active)
    assert not [i for i in notes.open_items(busy.db) if str(i["dedupe_key"]).startswith("job:")]


def test_a_database_that_was_locked_blocks_no_job(busy, monkeypatch):
    jobs, real, broken = busy.bot.jobs, busy.bot.jobs._save, [True]

    def save(job):
        if broken[0]:
            raise RuntimeError("database is locked")
        real(job)
    monkeypatch.setattr(jobs, "_save", save)
    with pytest.raises(RuntimeError):
        busy.hold("fetchimages:x")
    broken[0], done = False, []
    assert not jobs.active

    def work():
        broken[0] = True   # it comes at the end of the work
    jobs.submit(busy.bot._background(), "Fetching images", work, lambda job, r: done.append(job["state"]),
                resource="fetchimages:x")
    wait_for(lambda: done == ["completed"] and not jobs.active)


def test_work_a_restart_cut_off_is_told_once(busy):
    dead = {"title": "Fetching images", "state": "running", "owner_pid": 0, "owner_identity": "gone"}
    busy.db.set_setting("operator_job:a1", json.dumps({**dead, "id": "a1", "resource": "fetchimages:x",
                                                       "updated_at": NOW.isoformat()}))
    busy.db.set_setting("operator_job:a2", json.dumps({**dead, "id": "a2", "resource": "cstat:", "title": "Status",
                                                       "updated_at": NOW.isoformat()}))
    busy.bot._say_cut_off_jobs()
    item = notes.open_item(busy.db, "jobs-cut-off")
    assert "Fetching images" in item["body"] and "Status" not in item["body"] and item["section"] == notes.INFO
    assert "fetchimages:x" in [a["callback_data"] for a in item["actions"]]
    assert "(cut off by a restart)" in busy.bot.jobs_view()[0]
    notes.close(busy.db, item["id"])
    busy.bot._say_cut_off_jobs()
    assert not notes.has_open(busy.db, "jobs-cut-off")


def test_a_run_whose_card_could_not_be_sent_is_still_being_made(bench, monkeypatch):
    bot, db = bench.bot, bench.db
    run(db, 0, "producing")
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    real, down = bot._api, [True]

    def api(method, *a, **k):
        if down[0] and method == "sendMessage":
            raise RuntimeError("Telegram sendMessage failed: HTTP 502")
        return real(method, *a, **k)
    monkeypatch.setattr(bot, "_api", api)
    card = bot.send_progress_card("run_0", "Petra")
    assert card and db.get_active_progress()["run_id"] == "run_0"   # Progress and Home say it
    bot.update_progress_card(card, 2, 5, "Petra", "run_0", "Voice")
    assert db.get_active_progress()["step"] == 2 and not db.get_active_progress()["message_id"]
    down[0] = False
    bot.update_progress_card(card, 3, 5, "Petra", "run_0", "Pictures")   # sent at the next step
    mid = db.get_active_progress()["message_id"]
    assert mid and mid > 0 and bot._live_progress_card("run_0") == mid


def test_the_end_of_a_run_without_a_card_needs_none(bench, monkeypatch):
    run(bench.db, 0, "producing")
    assert bench.bot.finish_progress_card(telegram_bot.NO_CARD, "Petra", "run_0", success=False, error="x") is False
    assert bench.db.get_active_progress() is None


def test_the_others_of_an_album_are_answered(upload, monkeypatch):
    upload.at("file")
    gate = threading.Event()

    def receive(msg, image, state):
        gate.wait(30)
        upload.at("source")
        upload.bot.show_upload(upload.state())
    monkeypatch.setattr(upload.bot, "receive_guided_image", receive)
    monkeypatch.setattr(upload.bot, "drain", lambda: None)
    for _ in range(3):
        upload.send(photo=[{"file_id": "f"}])
    assert "2 more were not taken" in upload.text()
    gate.set()
    wait_for(lambda: not upload.bot.jobs.active)
    assert "2 more were not taken" in upload.text() and "Upload" in upload.text()   # also on the next question
    upload.bot.show_upload(upload.state())
    assert "not taken" not in upload.text()


def test_a_picture_that_waited_for_its_turn_is_not_late(upload, monkeypatch):
    fresh = []
    monkeypatch.setattr(upload.bot, "_process_update", lambda u, h: fresh.append(u.get("_fresh")))
    upload.send(photo=[{"file_id": "f"}], caption="/issue wrong map")
    assert fresh == [True]
    upload.send(photo=[{"file_id": "f"}], caption="/issue wrong map",
                date=int(time.time()) - telegram_bot.STALE_COMMAND_SECONDS - 5)
    assert fresh == [True] and "sent while the bot was off" in upload.text()


def test_an_old_copy_telegram_could_not_delete_goes_at_the_next_try(bench, monkeypatch):
    from src import layout_repost
    repost, asked, answer = bench.bot.layout.repost, [], ["Telegram deleteMessage failed: HTTP 502"]

    def api(method, *a, **k):
        asked.append(method)
        if answer[0]:
            raise RuntimeError(answer[0])
        return True
    monkeypatch.setattr(bench.bot, "_api", api)
    clock = [1000.0]
    monkeypatch.setattr(repost.layout, "clock", lambda: clock[0])
    repost._delete_old([101, 102])
    assert not json.loads(bench.db.get_setting(layout_repost.STUCK_KEY) or "[]")
    asked.clear()
    repost._delete_left(1001.0)
    assert not asked   # not before its time
    answer[0] = ""
    repost._delete_left(1031.0)
    assert asked and not json.loads(bench.db.get_setting(layout_repost.LEFT_KEY))
    answer[0] = "Telegram deleteMessage failed: HTTP 400 Bad Request: message can't be deleted for everyone"
    repost._delete_old([103])
    assert json.loads(bench.db.get_setting(layout_repost.STUCK_KEY)) == [103]


# ------------------------------------------------------------------ f. a page has its way out
def test_a_button_that_names_a_topic_starts_that_topic(db, monkeypatch, tmp_path):
    started = []

    def trigger(*a, extra=None, **k):
        started.append(extra)
        return notes.Outcome("Started.", done=True)
    sets(monkeypatch, db, ready=range(6))
    h = control.make_command_handler(db, lambda: None, trigger)
    wanted = db.list_all_topics()[4]["id"]
    assert (control._next_topic_or_none(db) or {}).get("id") != wanted
    before = db.get_topic_by_id(wanted).get("priority") or 0
    h("qrender", topic_ref(wanted))
    assert started == [["--topic-id", wanted]]
    assert (db.get_topic_by_id(wanted).get("priority") or 0) == before
    started.clear()
    control.end_run_starting(db)
    monkeypatch.setattr(db, "topic_holds", lambda lasting=False: {wanted: "Held: its review waits"})
    assert "its review waits" in h("qrender", topic_ref(wanted))[0] and not started
    db.record_topic_status(wanted, "failed")
    assert "earlier queue" in h("qrender", topic_ref(wanted))[0] and not started


@pytest.mark.parametrize("kind", ["review", "timeout"])
def test_a_held_topic_has_the_button_that_ends_its_hold(db, monkeypatch, tmp_path, kind):
    from src.db import HOLD_WORDS
    a_review(db)
    monkeypatch.setattr(db, "older_reviews", lambda: [{"run_id": "run_0"}])
    button = queue_page._hold_ends(db, topic_of(db), HOLD_WORDS[kind])
    assert button["callback_data"] == ("rvshow:" if kind == "review" else "v2.again:") + db.run_key("run_0")
    assert queue_page._hold_ends(db, topic_of(db, 3), HOLD_WORDS[kind]) is None
    assert queue_page._hold_ends(db, topic_of(db), "Held: too close to another sensitive topic") is None


@pytest.mark.parametrize("kind,needs", [("fb_text", False), ("fb_photo", False), ("tiktok", False), ("carousel", True)])
def test_a_post_with_no_way_on_does_not_need_you(db, live, kind, needs):
    pid = book(db, 0, -1, kind)
    db.update_scheduled_post(pid, "failed", detail={"error": "refused"})
    assert bool(posting_page.ordered(db)[0]) is needs
    if needs:   # ... nor one whose message you dismissed
        item = notes.post(db, notes.NEEDS, f"post-failed:{pid}", "Not posted", "x")
        notes.close(db, item["id"], notes.DISMISSED)
        assert not posting_page.ordered(db)[0]


def test_home_and_posting_name_the_same_posts(db, live):
    """Every counted message about a post stands on Posting, a tap from its episode; dismissed, on neither."""
    from src import message_table
    kinds = ("fb_text", "fb_photo", "tiktok", "carousel", "carousel")
    empty, items = notes.need_you(db)[0], []
    for n, kind in enumerate(kinds):
        pid = book(db, n, -1, kind)
        db.update_run(f"run_{n}", "published")
        if n == 4:   # its time ran out: no line of Posting's own spoke of it
            db.update_scheduled_post(pid, "expired", detail={"reason": "x"})
        else:
            db.update_scheduled_post(pid, "failed", detail={"error": "refused", "held": True, "binding": True})
        key = f"carousel-expired:{pid}" if n == 4 else f"post-failed:{pid}"
        items.append(notes.post(db, notes.NEEDS, key, "Not posted", "x", run=f"run_{n}")["id"])
        assert message_table.find(key).page == "Posting"
    notice_conditions.resolve_events(db)
    text, rows = posting_page.panel(db)
    assert notes.need_you(db)[0] - empty == len(posting_page.ordered(db)[0]) == len(kinds)
    assert all(f"cpost:{db.run_key(f'run_{n}')}" in codes(rows) for n in range(len(kinds)))
    assert "Nothing can be done: dismiss it on the pinned card" in text
    for item in items:
        notes.close(db, item, notes.DISMISSED)
    assert notes.need_you(db)[0] == empty and not posting_page.ordered(db)[0]


@pytest.mark.parametrize("mark", ["binding", "final"])
def test_a_carousel_that_never_posts_offers_no_new_booking(db, live, mark):
    pid = book(db, 0, -1, "carousel")
    db.update_run("run_0", "published")
    reel = db.add_scheduled_post("run_0", "reel", NOW.isoformat(), [])
    db.update_scheduled_post(reel, "published")
    db.update_scheduled_post(pid, "failed", detail={"error": "held", "held": True, mark: True})
    text, rows = posting_view.posting_episode(db, "run_0")
    assert not [c for c in codes(rows) if c.startswith("rebookask:")] and "It will not post" in text
    assert not posting_page.ordered(db)[0]


def test_a_final_hold_that_was_put_right_can_be_booked_again(db, live, tmp_path):
    pid = book(db, 0, -1, "carousel")
    (tmp_path / "carousel").mkdir()
    (tmp_path / "carousel" / "carousel_slide_1.jpg").write_bytes(b"x")
    db.update_run("run_0", "published", master_video_path=str(tmp_path / "master.mp4"))
    db.update_scheduled_post(pid, "failed", detail={"held": True, "final": True})
    assert not posting_view.never_posts(db, db.list_scheduled_posts(("failed",))[0])


def test_edit_text_says_first_that_it_must_wait(bench, monkeypatch):
    r = SimpleNamespace(key="1", posted={}, payload={"caption": "A caption"}, evidence=None)
    monkeypatch.setattr(bench.db, "get_active_progress", lambda: {"run_id": "r"})
    said = str(bench.bot.review._prompt({"run": "r", "face": "edit"}, r)[0])
    assert "A new text can be checked only once that has ended" in said


def test_back_from_a_facebook_question_leads_to_the_facebook_week():
    for code in ("fbtask", "fbtedit", "fbpask"):
        assert telegram_ui.parent_of(f"{code}:7") == "v2.week:"


def test_a_cancel_that_came_too_late_names_the_post(db, live):
    pid = book(db, 0, 1, "fb_text", "posting")
    assert "Facebook text post upload has begun" in posting_view.confirm_cancel(db, pid)[0]


def test_not_for_us_on_decide_can_be_taken_back(db, monkeypatch):
    from src import idea_pool, ideas, topic_proposer
    gone = []
    monkeypatch.setattr(idea_pool, "remove_pictures", lambda db, slug: gone.append(slug))
    monkeypatch.setattr(topic_proposer, "keep_spec", lambda slug, spec: None)
    monkeypatch.setattr(topic_proposer, "BANK", db.topic_bank_file)   # the store's lock lies beside the bank it guards
    monkeypatch.setattr(idea_pool, "undecided", topic_proposer.pending)
    monkeypatch.setattr(ideas, "decide_screen", lambda db, args="", said="", undo="": (said, undo))
    waiting = {s: {"title": s.upper(), "stage": "decide"} for s in ("a", "b")}
    db.set_setting(topic_proposer.PENDING_KEY, json.dumps(waiting))
    said, undo = handler(db)("ptskip", "0:a")
    assert undo == "a" and "Not for us: A" in said and not gone   # its pictures wait for the Undo
    said, _ = ideas.answer(db, "v2.ideaback", f"{ideas.WORD}:{ideas._mark('a')}", None)
    assert "Back on this page: A" in said and list(topic_proposer.pending(db)) == ["a", "b"]
    assert "cannot be brought back" in ideas.answer(db, "v2.ideaback", f"{ideas.WORD}:{ideas._mark('a')}", None)[0]
    handler(db)("ptskip", "0:a")
    handler(db)("ptskip", "0:b")
    assert gone == ["a"]   # one is kept, the last
