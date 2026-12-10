"""Post-RC batch 2026-12-09, lane L4: the Telegram bot's surfaces.

Each test renders the screen or message text the operator sees (fake Telegram client, nothing reaches a network).
"""
import json
import time
from datetime import UTC, datetime, timedelta

import pytest

from src import config, post_schedule, posting_view
from src.db import PipelineDatabase
from src.telegram_state import initialize


@pytest.fixture
def db(tmp_path):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": "stone_city", "title": "The Stone City"}]}), encoding="utf-8")
    store = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)
    initialize(store)
    return store


# ------------------------------------------------------------------ 1. Slots lists every enabled kind
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)   # Wed 09 Dec, 10:00 US Eastern


@pytest.fixture
def all_kinds(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", True)
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", ["sat", "sun"])
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    monkeypatch.setattr(config, "TIKTOK_OFFSET_MINUTES", 120)


def _day(text: str, label: str) -> str:
    """The lines of one day's block on the Slots screen."""
    return text.split(f"<b>{label}</b>")[1].split("\n\n")[0]


def test_slots_lists_free_text_post_photo_card_and_tiktok_slots(db, all_kinds):
    text, _ = posting_view.slots_screen(db, now=NOW)
    friday, monday = _day(text, "Fri 11 Dec"), _day(text, "Mon 14 Dec")
    assert "📝 Text post 09:00 EST · F2 “Myth vs evidence” · <b>free</b>" in friday
    assert "📝 Text post 09:00 EST · F1 “The Detail” · <b>free</b>" in monday
    assert "🏞 Photo card" in _day(text, "Sat 12 Dec") and "🏞 Photo card" in _day(text, "Sun 13 Dec")
    assert "🏞" not in friday and "📝" not in _day(text, "Sat 12 Dec")
    assert "🎵 TikTok 21:00 EST · <b>free</b> (follows the Reel)" in friday   # Friday's Reel is at 19:00
    # in time order: the 09:00 text post before the 12:00 Reel before the 14:00 TikTok
    assert friday.index("📝") < friday.index("🎬") < friday.index("🎵")
    # a slot already behind us today
    assert "📝" not in _day(text, "Wed 09 Dec")   # not a text post day


def test_slots_skip_a_kind_whose_flag_is_off(db, all_kinds, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", False)
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    text, _ = posting_view.slots_screen(db, now=NOW)
    assert "📝" not in text and "🏞" not in text and "🎵" not in text


def test_a_text_post_slot_whose_day_has_another_feed_post_is_not_offered_as_free(db, all_kinds):
    """One non-Reel Facebook feed post a day: a photo card booked on Friday (Post anyway) takes the day."""
    db.create_run("run_a", "stone_city")
    slot = datetime(2026, 12, 11, 19, 0, tzinfo=post_schedule.tz())
    db.add_scheduled_post("run_a", "fb_photo", slot.astimezone(UTC).isoformat(), [])
    friday = _day(posting_view.slots_screen(db, now=NOW)[0], "Fri 11 Dec")
    assert "📝 Text post 09:00 EST · F2 “Myth vs evidence” · not used:" in friday
    assert "one Facebook feed post a day" in friday and "<b>free</b>" not in friday.split("📝")[1].split("\n")[0]


def test_a_drafted_text_post_slot_says_it_waits_for_review(db, all_kinds):
    db.create_run("run_a", "stone_city")
    slot = datetime(2026, 12, 14, 9, 0, tzinfo=post_schedule.tz())
    pid = db.add_scheduled_post("run_a", "fb_text", slot.astimezone(UTC).isoformat(), [], status="draft")
    db.update_scheduled_post(pid, "draft", detail={"slot": slot.astimezone(UTC).isoformat()})
    monday = _day(posting_view.slots_screen(db, now=NOW)[0], "Mon 14 Dec")
    assert "📝 Text post 09:00 EST · F1 “The Detail” · draft waiting for your review" in monday


# ------------------------------------------------------------------ 2. a Re-render's old outcome line goes
def test_a_re_render_of_the_same_run_deletes_its_earlier_outcome_line(db, monkeypatch):
    from tests.test_ui01c_progress_panel import a_run, make_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    from src import resume_points
    monkeypatch.setattr(resume_points, "worth_resuming", lambda d, r=None: True)
    monkeypatch.setattr(resume_points, "kept_phrase", lambda d, r=None: "the script")
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    first = bot.send_progress_card(run, "Petra")
    db.update_run(run, "failed", error="RuntimeError: no track long enough")
    bot.finish_progress_card(first, "Petra", run, success=False, error="RuntimeError: no track long enough")
    line = db.get_telegram_card(f"layout:progress:{run}")["message_id"]   # a re-post may have moved the line
    assert "stopped at step" in fake.messages[line]["text"] and line not in fake.deleted
    db.update_run(run, "producing")   # Re-render: the same run id is made again
    panel = bot.send_progress_card(run, "Petra")
    assert line in fake.deleted and panel not in fake.deleted
    card = db.get_telegram_card(f"layout:progress:{run}")
    assert card["message_id"] == panel and not card["payload"].get("outcome")


# ------------------------------------------------------------------ 3. the progress card names the real sub-step
def _replay_step_one(db, tmp_path, calls, verdicts):
    """Step 1 through _write_and_check_script with an engine that reports as generate_script does: on every call,
    "Writing draft k of 3" per attempt and "Draft k of 3 rejected (…)" per structural rejection (`calls`: each
    call's attempts, True for a rejected one); `verdicts`: each fact check's notes, PASSED at the end."""
    import main
    from types import SimpleNamespace
    said = []
    payload = {"narration_script": "One. Two.", "hook_sentence": "One.", "origin": "gemini-free"}
    calls, verdicts = iter(calls), iter(verdicts)

    class FakeEngine:
        progress = None

        def generate_script(self, topic, revision_notes="", previous=None):
            attempts = next(calls)
            for k, rejected in enumerate(attempts, 1):
                self.progress(f"Writing draft {k} of 3")
                if rejected:
                    self.progress(f"Draft {k} of 3 rejected (hook opens on a label)")
            return dict(payload)

        def verify_claims(self, p, topic=None, allow_unreviewed_curated=False):
            notes = next(verdicts)
            return notes == "PASSED", p, notes

        def _load_curated(self, topic_id):
            return None
    db.create_run("run_x", "stone_city")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.script_engine, c.progress_msg_id = db, FakeEngine(), 7
    c._check_cancel = lambda run_id: None
    c.telegram_bot = SimpleNamespace(update_progress_card=lambda mid, step, total, title, run, text: said.append(text))
    c._write_and_check_script({"id": "stone_city", "title": "T"}, "run_x", tmp_path, dry_run=True)
    return said


def test_the_progress_card_follows_the_fact_check_rounds(db, tmp_path):
    import main
    said = _replay_step_one(db, tmp_path, [[False], [False]],
                            ["REJECTED by fact checker: 5 untraceable claim(s): a; b; c; d; e", "PASSED"])
    assert said == ["Writing draft 1 · attempt 1 of 3", "Fact check of draft 1", "Revising draft 1 (5 claims)",
                    "Revising draft 1 (5 claims) · attempt 1 of 3", "Fact check of draft 2"]
    assert main.findings_count("REJECTED: 2 untraceable claim(s): x | 2nd: 1 blocking claim(s): y") == 3


def test_the_card_numbers_drafts_one_way_through_the_real_toxic_rivers_sequence(db, tmp_path):
    """Dev run toxic_rivers (2026-12-09): attempt 1 failed the hook check, draft 1 had 18 untraceable claims, draft 2
    4 blocking claims from the second checker (its own attempt 1 failed the hook check too), draft 3 passed. The card
    read "Writing draft 2 of 3" then "Fact check of draft 1", and "Revising draft 1 (18 claims)" was overwritten at
    once by "Revision 1: writing draft 1 of 3" for the ten-minute revision."""
    said = _replay_step_one(db, tmp_path, [[True, False], [False], [True, False]], [
        "REJECTED by fact checker: 18 untraceable claim(s): " + "; ".join("c" * 18),
        "PASSED first check | second checker: 4 blocking claim(s): w; x; y; z",
        "PASSED"])
    assert said == [
        "Writing draft 1 · attempt 1 of 3",
        "Writing draft 1 · attempt 1 of 3 rejected (hook opens on a label)",
        "Writing draft 1 · attempt 2 of 3",
        "Fact check of draft 1",
        "Revising draft 1 (18 claims)",
        "Revising draft 1 (18 claims) · attempt 1 of 3",
        "Fact check of draft 2",
        "Revising draft 2 (4 claims)",
        "Revising draft 2 (4 claims) · attempt 1 of 3",
        "Revising draft 2 (4 claims) · attempt 1 of 3 rejected (hook opens on a label)",
        "Revising draft 2 (4 claims) · attempt 2 of 3",
        "Fact check of draft 3"]


def test_a_sub_step_inside_the_edit_limit_is_kept_for_the_next_redraw(db, monkeypatch):
    from tests.test_ui01c_progress_panel import a_run, make_bot
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    mid = bot.send_progress_card(run, "Petra")
    bot.update_progress_card(mid, 1, 5, "Petra", run, "Writing draft 1 of 3")
    bot.update_progress_card(mid, 1, 5, "Petra", run, "Fact check of draft 1")   # within 1.2 s: not drawn now
    assert db.get_active_progress()["details"] == "Fact check of draft 1"         # the ticker draws it next


# ------------------------------------------------------------------ 4. /produce names the review holding the slot
def test_produce_refused_by_a_review_wait_names_the_review_and_how_to_free_it(db):
    import main
    db.create_run("run_w", "stone_city")
    db.update_run("run_w", "pending_approval", script_payload={"title": "The City Inside the Hill"})
    db.record_approval("run_w", "stone_city", None)
    refused = main.reserve_batch(db, 2, lambda: pytest.fail("launched"), lambda: main.busy_reply(db, 4242))
    assert refused.done is False
    text = str(refused)
    assert f"run #{db.run_key('run_w')} “The City Inside the Hill” is waiting for your review" in text
    assert "Approve, Reject or Regenerate it on its review card to free the slot" in text and "PID" not in text
    db.update_approval_decision("run_w", "approved")   # decided: no review holds the slot any more
    assert main.busy_reply(db, 4242) == ("A production run is already in progress (PID 4242). Watch Telegram for "
                                         "progress updates.")


def test_an_older_undecided_review_behind_a_newer_run_is_not_named(db):
    """Dev DB (2026-12-09): #52 Nazca never got a decision and six runs came after it. With the slot held after
    Approve (the newer run publishing) or at a worker's start, /produce named #52, which frees nothing."""
    import main
    db.create_run("run_old", "stone_city")
    db.update_run("run_old", "pending_approval", script_payload={"title": "The Desert Lines"})
    db.record_approval("run_old", "stone_city", None)
    with db._conn() as conn:   # made a day before the newer run
        conn.execute("UPDATE runs SET created_at=datetime('now', '-1 day') WHERE run_id='run_old'")
    db.create_run("run_new", "stone_city")
    db.update_run("run_new", "approved")   # approved: the worker publishes it, holding the slot
    assert main.review_holding_slot(db) is None
    assert main.busy_reply(db, 4242) == ("A production run is already in progress (PID 4242). Watch Telegram for "
                                         "progress updates.")
    db.create_run("run_q", "stone_city")   # a queued run is not the newest run made
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status='queued' WHERE run_id='run_q'")
        conn.execute("UPDATE runs SET created_at=datetime('now', '-2 day') WHERE run_id='run_new'")
    assert main.review_holding_slot(db) == "run_old"   # now the newest made run: it does hold the slot


def test_a_run_being_made_is_not_called_a_review_wait(db):
    import main
    db.create_run("run_w", "stone_city")
    db.update_run("run_w", "pending_approval", script_payload={"title": "Waiting"})
    db.record_approval("run_w", "stone_city", None)
    db.create_run("run_m", "stone_city")
    db.update_run("run_m", "producing")
    db.set_active_progress(run_id="run_m", topic_title="Made", step=2, total_steps=5)
    assert main.review_holding_slot(db) is None
    assert main.busy_reply(db).startswith("A production run is already in progress.")


# ------------------------------------------------------------------ 5. a queued operator job says what it waits on
def test_a_job_queued_behind_busy_workers_says_how_many_it_waits_behind(db, monkeypatch):
    from types import SimpleNamespace
    from tests.test_ui01c_progress_panel import make_bot
    bot, _ = make_bot(db, monkeypatch)
    pending = []
    bot._workers = SimpleNamespace(submit=pending.append, _max_workers=2,   # nothing starts until popped
                                   shutdown=lambda **kw: None)
    drawn = []
    monkeypatch.setattr(bot, "notify", lambda text, **kw: drawn.append(text) or 500 + len(drawn))
    monkeypatch.setattr(bot, "update_navigation_target", lambda target, text, buttons: drawn.append(text) or True)
    for n in range(3):
        bot.start_operator_job(f"Job {n}", lambda: "done", resource=f"r{n}")
    assert len(drawn) == 1 and "Waiting behind 2 jobs: it starts when a worker is free" in drawn[0]
    assert drawn[0].startswith("⏳ <b>Job 2</b>")
    text, _ = bot.jobs_view()
    assert "⏳ Job 2 · waiting behind 2 jobs" in text and "Job 0 · waiting" not in text
    pending.pop(0)()   # Job 0 ends: Job 2 now waits behind Job 1 alone, until a worker takes it
    assert "⏳ Job 2 · waiting" not in bot.jobs_view()[0]   # one worker is free: it is next to start
    pending.pop()()    # it starts: its screen is the running one, without the waiting line
    assert "Waiting behind" not in [t for t in drawn if t.startswith("⏳ <b>Job 2</b>")][-1]


# ------------------------------------------------------------------ 6. a second review sheet names the one it replaces
def test_a_second_review_sheet_names_the_pending_sheet_it_replaces(db, tmp_path):
    from src.control import make_command_handler
    from src.credits import load_credits, save_credits
    from tests.test_control import _image_set
    _image_set(tmp_path, "stone_city", n=10)
    other = _image_set(tmp_path, "other_city", n=10)
    sent = []
    h = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                             send_photo=lambda p, cap, btns: sent.append(cap) or True)
    assert h("review", "stone_city") == ""
    assert "Shown in place of" not in sent[-1]
    h("review", "other_city")
    assert ("↪ Shown in place of #1 · The Stone City, whose sheet still waits for your review: 🖼 Other topics "
            "opens it again.") in sent[-1]
    h("review", "other_city")   # the same sheet again: nothing is replaced
    assert "Shown in place of" not in sent[-1]
    credits = load_credits(other)
    save_credits(other, {**credits, "reviewed": True})   # an approved set leaves nothing waiting
    h("review", "stone_city")
    assert "Shown in place of" not in sent[-1]


# ------------------------------------------------------------------ 7. Queue's Bump/Drop only on topics in line
def test_queue_bump_and_drop_during_a_render_skip_a_held_topic(db, monkeypatch):
    from src.control import make_command_handler
    topics = [{"id": f"t{i}", "title": f"Topic {i}", "status": "queued", "priority": 0} for i in range(1, 5)]
    topics[1]["status"] = "in_production"   # #2 is being made; #1 is held (its review waits), so not in line
    monkeypatch.setattr(db, "list_all_topics", lambda: topics)
    monkeypatch.setattr(db, "ranked_topics", lambda: [topics[2], topics[3]])
    monkeypatch.setattr(db, "get_next_topic", lambda: topics[2])
    text, rows = make_command_handler(db, lambda: None, lambda: "")("qrefresh", "")
    labels = [b["text"] for row in rows for b in row]
    assert "⏳ Rendering #2 · progress" in labels
    assert "⬆ Bump #4" in labels and "🗑 Drop #3" in labels
    assert not any(label.endswith("#1") for label in labels)   # before: "⬆ Bump #1" on the held topic


# ------------------------------------------------------------------ 8. proposal cards: checks run, or why not
def test_the_research_call_must_assess_each_proposal_and_the_card_says_why_a_check_is_skipped(monkeypatch):
    from src import topic_proposer
    from tests.test_qf73_topic_bank import _proposal
    schema = topic_proposer.AssessedProposals.model_json_schema()
    item = schema["$defs"]["AssessedProposal"]
    assert {"sensitivity", "region_group"} <= set(item["required"])   # the model cannot leave them out
    text = topic_proposer.proposal_text(_proposal(
        hook="The Stone City was built by an unknown people long ago in the hills.",
        sensitivity=["Editorial sensitivity assessment pending"]))
    assert "⚠️ Sensitivity not assessed by the research step: it counts as sensitive" in text
    assert "assessment pending" not in text
    assert ("ℹ️ Suggested hook not used (the first sentence is a 14-word sentence): the writer writes the opening "
            "from the verified facts") in text
    assert "Hook fails the opening rule" not in text


# ------------------------------------------------------------------ 9. dashboard card checks: accurate and named
def test_card_checks_leave_out_a_run_waiting_for_review_and_name_the_runs_not_recorded(db, tmp_path, monkeypatch):
    from src import control
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    for run_id, status in (("run_wait", "pending_approval"), ("run_gone", "interrupted")):
        db.create_run(run_id, "stone_city")
        db.update_run(run_id, status)
    line = control.health_line(db)
    # the review wait records its checks once decided: before, this said "2 not recorded"
    assert line.endswith(f"card checks: 1 not recorded (#{db.run_key('run_gone')})")


# ------------------------------------------------------------------ 10. the first review tap after a restart
def test_the_first_review_tap_after_a_restart_draws_although_the_old_process_held_the_lease(tmp_path, monkeypatch):
    """A bot stopped without releasing the renderer lease (a restart that kills it) left it held for up to 90 s;
    the new bot's review panel asked that dead renderer to draw, so the first tap changed nothing."""
    from src import process_state, telegram_layout
    from src.db import PipelineDatabase as Store
    from tests import test_ui01e_review_panel as ui
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": f"0{i}_topic", "title": f"Topic {i}", "hook": "h",
                                            "location": {"name": "X", "country": "Y"}} for i in range(1, 4)]}),
                    encoding="utf-8")
    store = Store(db_path=tmp_path / "test.db", topic_bank_file=bank)
    bot, fake = ui.make_bot(store, monkeypatch)
    root, payload = ui.a_review(store, tmp_path, monkeypatch, "rs")
    mid = ui.deliver(bot, store, root, payload, "rs")
    # the restart: the old bot's lease is still in the database, its process gone (pid 424242, ended)
    store.set_setting(telegram_layout.LEASE_KEY, json.dumps(
        {"owner": "424242-1", "pid": 424242, "identity": "1", "until": time.time() + 80}))
    real = process_state.identity
    monkeypatch.setattr(process_state, "identity", lambda pid: None if int(pid) == 424242 else real(pid))
    fake.calls.clear()
    ui.tap(bot, f"rvt:{store.run_key('rs')}:scr", mid)
    assert [m for m, _ in fake.calls if m == "editMessageCaption"], "the Script tab was not drawn"
    assert telegram_layout.holder(store) == bot.layout.owner
    # a live holder (this very process, another bot's owner) still keeps it
    telegram_layout.release(store, bot.layout.owner)
    assert telegram_layout.acquire(store, "the-daemon") and not telegram_layout.acquire(store, "another")


def test_a_lease_whose_holder_could_not_read_its_own_identity_is_kept_until_it_expires(db, monkeypatch):
    """A holder that stored "unknown" (it could not read its own creation time) is alive to a process that can
    read it: any observed identity differs from "unknown", so the lease was taken from a live process."""
    from src import process_state, telegram_layout
    db.set_setting(telegram_layout.LEASE_KEY, json.dumps(
        {"owner": "777-1", "pid": 777, "identity": "unknown", "until": time.time() + 80}))
    monkeypatch.setattr(process_state, "identity", lambda pid: "133000000000000000")   # readable from here
    assert telegram_layout.holder(db) == "777-1" and not telegram_layout.acquire(db, "another")
    assert telegram_layout.acquire(db, "another", now=time.time() + 81)   # its time still decides


# ------------------------------------------------------------------ 11 and 12. review-card tabs and Covers
@pytest.fixture
def review_bot(tmp_path, monkeypatch):
    from PIL import Image
    from src.db import PipelineDatabase as Store
    from tests import test_ui01e_review_panel as ui
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": "01_topic", "title": "Topic 1", "hook": "h",
                                            "location": {"name": "X", "country": "Y"}}]}), encoding="utf-8")
    store = Store(db_path=tmp_path / "test.db", topic_bank_file=bank)
    bot, fake = ui.make_bot(store, monkeypatch)
    root, payload = ui.a_review(store, tmp_path, monkeypatch, "cv")
    Image.new("RGB", (20, 20), "green").save(root / "thumbnail_profile_grid.jpg")
    mid = ui.deliver(bot, store, root, payload, "cv")
    return ui, store, bot, fake, mid


def test_covers_open_in_the_review_panel_and_the_open_tab_has_no_dead_button(review_bot):
    ui, store, bot, fake, mid = review_bot
    key = store.run_key("cv")
    assert ui.callback_for(fake, mid, "🎨 Covers") == f"rvt:{key}:cov"   # before: ccov, drawn in the dashboard above
    fake.calls.clear()
    ui.tap(bot, f"rvt:{key}:cov", mid)
    assert [m for m, _ in fake.calls if m == "editMessageMedia"]                # drawn in the review panel itself
    assert not [m for m, _ in fake.calls if m == "sendMessage"]
    shown = fake.messages[mid]["caption"]
    assert shown.startswith("<b>🎬 Review 1 of 1 · Covers 1 of 2</b>") and "Final cover" in shown
    assert ui.labels(fake, mid)[-1] == ["← Summary"]                             # the way back, its own row
    assert not any(label.startswith("✓") for row in ui.labels(fake, mid) for label in row)
    ui.tap(bot, f"rvi:{key}:2", mid)
    assert "Profile-grid tile" in fake.messages[mid]["caption"]
    ui.tap(bot, f"rvt:{key}:sum", mid)
    assert "🎨 Covers" in [label for row in ui.labels(fake, mid) for label in row]
