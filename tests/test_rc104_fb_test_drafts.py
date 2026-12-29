"""rc104: the Facebook posts' screens say why they are empty, and a dry-run bot can write test drafts.

A bot run without the daemon showed "Text posts: on" and "The next one: ..." while nothing wrote a draft and the log
said nothing. The planner now leaves one line in the log and its time (feed_switch.beat); the screens say what holds
the drafts back; and 🧪 Draft now (test) writes drafts that are no posts (src/fb_text_trial.py). The desk, the stand-in
models and the clock are tests/test_rc100_daily_text.py's; nothing reaches a network."""
import inspect
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
import test_rc100_daily_text as day

from src import config, control, fb_text_post as ft, fb_text_supply as supply, fb_text_trial as trial
from src import fb_text_week as week, feed_budget, feed_switch, job_names, operator_jobs, telegram_ui
from src.posting_view import POSTS_ONLY_PROMOTED_KEY

desk, models, clock = day.desk, day.models, day.clock
SUNDAY, MONDAY, _codes, _dates, ENTRY = day.SUNDAY, day.MONDAY, day._codes, day._dates, day.ENTRY
PLAN_LOG = "src.fb_text_post"


@pytest.fixture(autouse=True)
def no_planner_here(monkeypatch):
    monkeypatch.setattr(feed_switch, "_here", False)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)


def _dry(db, dry=True):
    control.record_run_mode(db, dry)
    db.set_setting(POSTS_ONLY_PROMOTED_KEY, "true" if dry else "false")


@pytest.fixture
def dry(desk, models, clock):
    """A dry-run bot: every episode is a finished dry run, none is published."""
    _dry(desk)
    with desk._conn() as conn:
        conn.execute("UPDATE runs SET status = 'simulated'")
    desk.models = models
    return desk


def _rows(db):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM scheduled_posts").fetchone()[0]


# ------------------------------------------------------------------ the planner's line in the log, and its time
def test_a_planning_pass_leaves_one_line_with_the_slots_the_drafts_and_each_reason(desk, models, clock, caplog):
    with desk._conn() as conn:   # one episode: a week of five days cannot be filled from it
        conn.execute("UPDATE runs SET status = 'failed' WHERE run_id != ?", (f"run_{desk.topics[0]}",))
    with caplog.at_level(logging.INFO, logger=PLAN_LOG):
        made = ft.plan_drafts(desk, SUNDAY)
    lines = [r.getMessage() for r in caplog.records if "plan:" in r.getMessage()]
    assert len(lines) == 1 and len(made) == 1
    assert "Facebook text post plan: 5 slot(s) looked at, 1 draft(s) written. No draft for " in lines[0]
    assert lines[0].count("nothing left fits") == 4 and "2027-01-0" in lines[0]
    at, why = feed_switch.last_pass(desk, "text")
    assert at == SUNDAY and why == ""


@pytest.mark.parametrize("hold, said", [("off", "text posts are off"), ("paused", "the bot is paused"),
                                        ("braked", "this week's limit"), ("full", ft.NO_DAY)])
def test_a_pass_that_looks_at_no_slot_says_why(desk, models, clock, caplog, hold, said):
    if hold == "off":
        feed_switch.choose(desk, "text", False)
    elif hold == "paused":
        desk.set_setting(control.PAUSED_KEY, "true")
    elif hold == "braked":
        desk.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD}))
    else:
        ft.plan_drafts(desk, SUNDAY)
    with caplog.at_level(logging.INFO, logger=PLAN_LOG):
        assert ft.plan_drafts(desk, SUNDAY) == []
    line = [r.getMessage() for r in caplog.records if "plan:" in r.getMessage()][-1]
    assert f"0 slot(s) looked at, 0 draft(s) written, because {said}" in line
    assert feed_switch.last_pass(desk, "text") == (SUNDAY, ft.NO_DAY if hold == "full" else "")


def test_the_pass_the_daemon_does_not_begin_is_logged_and_keeps_its_time(desk, caplog):
    desk.set_setting(control.PAUSED_KEY, "true")
    with caplog.at_level(logging.INFO, logger=PLAN_LOG):
        ft.not_planned(desk, ft.PHOTO_LANE, SUNDAY)
    assert "Facebook photo card plan: 0 slot(s) looked at, 0 draft(s) written, because photo cards are off" in (
        caplog.records[-1].getMessage())
    assert feed_switch.last_pass(desk, "photo")[0] == SUNDAY and feed_switch.last_pass(desk, "text")[0] is None
    ft.not_planned(None, ft.TEXT_LANE, SUNDAY)   # never stops the daemon's job


def test_a_planner_counts_as_running_here_or_within_three_missed_passes(desk):
    """Review of rc104, 2: a planner that stopped was said to run for a day, so a bot promised "The next one"."""
    assert feed_switch.ALIVE == timedelta(minutes=90)
    assert not feed_switch.planner_runs(desk, SUNDAY)
    feed_switch.beat(desk, "photo", SUNDAY - timedelta(minutes=80))
    assert feed_switch.planner_runs(desk, SUNDAY)
    assert not feed_switch.planner_runs(desk, SUNDAY + timedelta(minutes=15))   # 95 minutes: three passes missed
    feed_switch.beat(desk, "photo", SUNDAY - timedelta(hours=23))
    assert not feed_switch.planner_runs(desk, SUNDAY)
    desk.set_setting(feed_switch.PLANNED + "fb_text", "not a record")
    assert not feed_switch.planner_runs(desk, SUNDAY + timedelta(hours=2))
    feed_switch.planner_starts()
    assert feed_switch.planner_runs(desk, SUNDAY + timedelta(days=30))


# ------------------------------------------------------------------ the screens say why
def test_facebook_posts_names_the_next_one_only_where_drafts_are_written(desk):
    text = feed_switch.screen(desk, "text")[0]
    assert "Text posts: on" in text and "The next one" not in text and feed_switch.NO_PLANNER in text
    assert feed_switch.NO_PLANNER in feed_switch.answer(desk, "v2.feedask", "photo")[0]
    feed_switch.beat(desk, "text", datetime.now(UTC))
    text = feed_switch.screen(desk, "text")[0]
    assert "The next one: " in text and feed_switch.NO_PLANNER not in text
    assert "within half an hour" in feed_switch.answer(desk, "v2.feedask", "photo")[0]
    feed_switch.choose(desk, "text", False)
    desk.set_setting(feed_switch.PLANNED + "fb_text", "")
    assert feed_switch.NO_PLANNER not in feed_switch.screen(desk)[0]   # both off: nothing is missing


def test_an_empty_week_says_what_holds_the_drafts_back(desk, models, clock):
    def said():
        text = week.screen(desk, SUNDAY)[0]
        assert "No post is waiting for you." in text
        return text
    assert feed_switch.NO_PLANNER in said()
    feed_switch.beat(desk, "photo", SUNDAY)   # a planner runs, and the text posts' first pass is still to come
    assert "The first drafts are written at the next planning pass" in said()
    desk.set_setting(control.PAUSED_KEY, "true")
    assert "The bot is paused" in said()
    desk.set_setting(control.PAUSED_KEY, "false")
    desk.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD}))
    assert "Held by the weekly cost brake: this week" in said()
    desk.set_setting(feed_budget.SPENT, "")
    with desk._conn() as conn:
        conn.execute("UPDATE runs SET status = 'simulated'")
    assert "No episode is published yet, so no post can be written, except a date in history." in said()
    ft.plan_drafts(desk, SUNDAY)              # nothing to tell: each day says so itself, once
    text = said()
    assert "Monday: no draft, because nothing left fits" in text and "No episode is published" not in text
    feed_switch.choose(desk, "text", False)
    assert "Text posts and photo cards are off." in said()


def test_a_week_with_no_free_day_says_so(desk, models, clock):
    ft.plan_drafts(desk, SUNDAY)
    with desk._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'cancelled'")
    ft.plan_drafts(desk, SUNDAY)
    assert "Text posts: no day left this week is free for one." in week.screen(desk, SUNDAY)[0]


# ------------------------------------------------------------------ the test drafts
def test_the_button_is_on_a_dry_run_bot_only(desk):
    def offered():
        return trial.ASK + ":" in _codes(week.screen(desk, SUNDAY)[1])
    _dry(desk)
    assert offered()
    started = []
    for runs, posting in ((False, "false"), (True, "false"), (False, "true")):   # either one saying live: no button
        control.record_run_mode(desk, runs)
        desk.set_setting(POSTS_ONLY_PROMOTED_KEY, posting)
        assert not offered() and not trial.allowed(desk)
        assert "only on a bot whose runs are dry runs" in trial.answer(desk, trial.ASK, "", None, SUNDAY)[0]
        text, rows = trial.answer(desk, trial.GO, "any", lambda: started.append(1), SUNDAY)
        assert "only on a bot whose runs are dry runs" in text and not started
        with pytest.raises(operator_jobs.Refusal):
            trial.job(desk, SUNDAY)


def test_the_first_tap_says_what_it_does_and_costs_and_the_confirmation_is_used_once(dry):
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": 1.5}))
    text, rows = trial.answer(dry, trial.ASK, "", None, SUNDAY)
    assert "Write 3 test drafts now?" in text and "never booked, never posted" in text
    assert "$1.50 of $8.00 used so far" in text and "stops at the limit" in text
    started = []
    code = next(c for c in _codes(rows) if c.startswith(trial.GO + ":")).partition(":")[2]
    assert trial.answer(dry, trial.GO, code, lambda: started.append(1), SUNDAY) is None and started == [1]
    assert "used or ran out" in trial.answer(dry, trial.GO, code, lambda: started.append(1), SUNDAY)[0]
    assert started == [1] and not dry.models.prompts              # the question and the tap ask no model
    dry.set_setting(control.PAUSED_KEY, "true")
    assert "The bot is paused" in trial.answer(dry, trial.ASK, "", None, SUNDAY)[0]
    dry.set_setting(control.PAUSED_KEY, "false")
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD}))
    assert "limit for writing them is reached" in trial.answer(dry, trial.ASK, "", None, SUNDAY)[0]


def test_the_planner_finds_nothing_on_a_dry_run_bot_and_the_test_writes_three(dry):
    assert ft.plan_drafts(dry, SUNDAY) == [] and not dry.models.prompts
    text, rows = trial.job(dry, SUNDAY)
    assert "Test drafts: 3 written" in text and text.count("passed 6 checks") == 3 and text.count("TEST · ") == 3
    assert "would not have written" not in text                          # Monday to Wednesday are days of the plan
    assert _codes(rows) == [trial.ASK + ":show", "v2.week:"]
    assert len(dry.models.prompts) == 3 and len(dry.models.reads) == 3    # the writer and the second reader, each
    text, rows = trial.answer(dry, trial.ASK, "show", None, SUNDAY)
    assert text.count("🧪 TEST · ") == 3 and "TEST drafts" in text and day.QUESTION in text
    assert text.count("Passed: the rules of its format") == 3 and text.count("Second reader: ") == 3
    assert text.count("The second reader also says: humour no; holds something back no") == 3
    assert text.count("Evidence: https://") >= 3
    assert "pulls to the last line 5/5" in text and "<b>Fact " in text
    held = json.loads(dry.get_setting(trial.STORE))
    assert len({d["topic_id"] for d in held["drafts"]}) == 3              # the rotation holds: three topics
    assert supply.episodes(dry) == []                                     # widened inside the job only


def test_a_test_draft_is_no_post_and_takes_no_day(dry):
    """Nothing that offers, books, swaps or posts reads anything but scheduled_posts, and the ledger's rows."""
    said, say = day._said()
    before = (ft.open_days(dry, SUNDAY, week.week_end(SUNDAY)), dry.get_setting(week.EMPTY),
              dry.get_setting(feed_budget.TRIED))
    trial.job(dry, SUNDAY)
    assert _rows(dry) == 0 and dry.list_scheduled_posts(("pending",)) == []    # what the posting pass reads
    assert dry.list_scheduled_posts((*ft.EVERY, "test")) == []
    assert week.posts(dry, SUNDAY) == [] and week.drafts(dry, SUNDAY) == []    # the week's page and Approve all
    assert week.consent(dry, SUNDAY) == (None, [], [])
    assert week.do_swaps(dry, say, SUNDAY) == [] and not said                  # Swap
    assert "v2.weekask" not in str(week.screen(dry, SUNDAY)[1])
    assert supply.told(dry) == []                                              # none of its facts counts as told
    from src import fb_post_report
    assert "TEST" not in fb_post_report.screen(dry, SUNDAY)[0]                 # nor in what the posts bring
    with dry._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM content_ledger").fetchone()[0] == 0
    assert before == (ft.open_days(dry, SUNDAY, week.week_end(SUNDAY)), dry.get_setting(week.EMPTY),
                      dry.get_setting(feed_budget.TRIED))
    with dry._conn() as conn:                                                  # once published, the real drafts come
        conn.execute("UPDATE runs SET status = 'published'")
    assert len(ft.plan_drafts(dry, SUNDAY, say=say)) == 5 and "TEST" not in said[0][0]


def test_the_test_stops_at_the_week_s_limit_and_when_paused(dry, monkeypatch):
    real = ft.write_copy

    def costly(db, *a, **k):
        db.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD}))
        return real(db, *a, **k)
    monkeypatch.setattr(ft, "write_copy", costly)
    text, _ = trial.job(dry, SUNDAY)
    assert "Test drafts: 1 written" in text and text.count("no draft, because this week") == 2
    with pytest.raises(operator_jobs.Refusal, match="limit"):
        trial.job(dry, SUNDAY)
    dry.set_setting(feed_budget.SPENT, "")
    dry.set_setting(control.PAUSED_KEY, "true")
    with pytest.raises(operator_jobs.Refusal, match="paused"):
        trial.job(dry, SUNDAY)


def test_a_draft_that_fails_the_checks_gives_way_to_another_topic_and_says_what_failed(dry):
    dry.models.scores = [{"pulls": 1}, {"pulls": 1}]     # the first topic's draft and its rewrite fail the reader
    trial.job(dry, SUNDAY)
    drafts = json.loads(dry.get_setting(trial.STORE))["drafts"]
    assert all(d.get("text") for d in drafts) and len(dry.models.prompts) == 5
    dry.models.scores = [{"pulls": 1}] * 40              # no topic passes: the same checks, no weaker path
    text, _ = trial.job(dry, SUNDAY)
    assert "Test drafts: 0 written" in text and "drafts failed the checks" in text
    shown = trial.shown(dry)[0]
    assert "No draft, because the writer&#x27;s drafts failed the checks." in shown and "• " in shown


def test_an_outage_costs_its_day_and_a_cancel_stops_the_job(dry, monkeypatch):
    dry.models.down = True
    text, _ = trial.job(dry, SUNDAY)
    assert "Test drafts: 0 written" in text and text.count("no draft, because") == 3 and _rows(dry) == 0
    with dry._conn() as conn:
        conn.execute("UPDATE runs SET status = 'failed'")
    text, _ = trial.job(dry, SUNDAY)                     # nothing to tell: each day says what is missing
    assert text.count("no draft, because no episode is finished, and the calendar has no usable date") == 3
    dry.models.down = False
    with dry._conn() as conn:
        conn.execute("UPDATE runs SET status = 'simulated' WHERE run_id = ?", (f"run_{dry.topics[0]}",))
    text, _ = trial.job(dry, SUNDAY)                     # one episode: its topic is not told two days running
    assert "Test drafts: 1 written" in text and "topic is told within 7 days of it or kept off it" in text
    monkeypatch.setattr(trial, "checkpoint", lambda: (_ for _ in ()).throw(operator_jobs.JobCancelled("x")))
    with pytest.raises(operator_jobs.JobCancelled):
        trial.job(dry, SUNDAY)
    assert not ft._planning.locked()


def test_it_waits_for_the_planner_s_turn_and_a_video_goes_first(dry, monkeypatch):
    waited = []
    monkeypatch.setattr(trial.time, "sleep", lambda s: (waited.append(s), dry.set_setting("active_progress", "")))
    monkeypatch.setattr(type(dry), "get_active_progress", lambda self: {"run_id": "r"} if not waited else None)
    trial.job(dry, SUNDAY)
    assert waited == [trial.LOOK_AGAIN]
    calls = []
    monkeypatch.setattr(trial, "checkpoint", lambda: calls.append(1) or (
        ft._planning.release() if ft._planning.locked() and len(calls) > 3 else None))
    ft._planning.acquire()                               # a planning pass is writing
    monkeypatch.setattr(trial, "MOST", 1)
    assert "1 written" in trial.job(dry, SUNDAY)[0] and not ft._planning.locked()


def test_every_day_with_a_date_tells_it_and_says_what_the_planner_would_not_have_written(dry, monkeypatch):
    """No episode at all: the dates alone. The planner's plan and its dates-a-week rule stay as they are."""
    _dates(ENTRY, {**ENTRY, "month_day": "01-06", "subject": "Harbor bell", "year": 1931,
                   "event": "On January 6, 1931, a harbor bell was raised."})
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f2"])
    with dry._conn() as conn:
        conn.execute("UPDATE runs SET status = 'failed'")
    text, _ = trial.job(dry, SUNDAY)
    monday, tuesday, wednesday = json.loads(dry.get_setting(trial.STORE))["drafts"]
    assert "no episode is finished" in monday["why"] and "text" not in monday
    assert tuesday["format"] == wednesday["format"] == "F5" and "1927" in tuesday["text"] + tuesday["run_id"]
    assert ft.EVIDENCE not in tuesday["checks"] and len(tuesday["checks"]) == 5     # a date's facts: checked before
    assert tuesday["only_here"] == wednesday["only_here"] == trial.NO_PLAN_DAY       # two a week: Monday and Friday
    assert text.count("The planner would not have written it: it is not a day your plan has a text post on") == 2
    shown = trial.shown(dry)[0]
    assert shown.count("In this test only.") == 2 and "Fact-checked on 2026-12-27" in shown
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "tue:f5", "wed:f3", "thu:f4", "fri:f2"])
    trial.job(dry, SUNDAY)
    _, tuesday, wednesday = json.loads(dry.get_setting(trial.STORE))["drafts"]
    assert "only_here" not in tuesday and wednesday["only_here"] == trial.ONE_DATE   # its one date a week is Tuesday's
    assert supply.DATES_A_WEEK == 1 and feed_switch.PLANS == {
        "two": ["mon:f1", "fri:f2"], "every": ["mon:f1", "tue:f5", "wed:f3", "thu:f4", "fri:f2"]}
    assert _rows(dry) == 0 and supply.told(dry) == []                                # the dates stay untold


def test_a_draft_a_real_check_refuses_is_no_test_draft_either(dry, monkeypatch):
    """One path: fb_text_post.write_copy, with the planner's own arguments but a key no post has."""
    real, asked = ft.write_copy, []
    monkeypatch.setattr(ft, "write_copy", lambda *a, **k: asked.append((a, k)) or real(*a, **k))
    monkeypatch.setattr(day, "QUESTION", "Tell us in the comments what you think?")    # engagement bait
    text, _ = trial.job(dry, SUNDAY)
    assert "Test drafts: 0 written" in text and len(asked) == 3 * ft.TRIES
    assert all(a[0] is dry and a[4] == trial.POST_KEY and not k for a, k in asked)
    assert "• " in trial.shown(dry)[0] and "comments" in trial.shown(dry)[0]           # the rule it failed, by name
    monkeypatch.setattr(day, "QUESTION", "Would you have kept going, or walked away?")
    dry.models.scores = [{"pulls": 3}] * 40                                            # below the reader's bar of 4
    text, _ = trial.job(dry, SUNDAY)
    assert "Test drafts: 0 written" in text and "pulls to the last line 3/5 (at least 4 each)" in trial.shown(dry)[0]


def test_the_test_drafts_are_wired_into_the_bot_and_its_jobs(dry):
    started = []
    handle = control.make_command_handler(dry, lambda: None, lambda *a: "",
                                          run_actions={trial.GO: lambda: started.append(1)})
    text, rows = handle("v2.week", "")
    assert trial.BUTTON in [b for row in rows for b in row] and telegram_ui.long_labels(rows) == []
    text, rows = handle(trial.ASK, "")
    assert "test draft" in text and telegram_ui.long_labels(rows) == []
    assert handle(trial.GO, next(c for c in _codes(rows) if c.startswith(trial.GO + ":")).partition(":")[2]) is None
    assert started == [1]
    trial.job(dry, SUNDAY)
    for code, arg in ((trial.ASK, "show"), (trial.ASK, ""), (trial.GO, "stale")):
        text, rows = handle(code, arg)
        assert text and code in telegram_ui.SCREENS and telegram_ui.long_labels(rows) == []
        assert sum(c == "cdash:" for c in _codes(telegram_ui.with_nav(rows, telegram_ui.parent_of(code)))) == 1
    assert trial.GO in telegram_ui.STARTS and trial.ASK in telegram_ui.OPENS_ONLY
    assert {trial.ASK, trial.GO} <= telegram_ui.NOT_REPLAYABLE
    assert control.audit_action_name(trial.GO + ":x") == "Write test drafts"
    assert job_names.KINDS[trial.RESOURCE] == job_names.GIVEN
    no_start = control.make_command_handler(dry, lambda: None, lambda *a: "")
    code = next(c for c in _codes(no_start(trial.ASK, "")[1]) if c.startswith(trial.GO + ":"))
    assert "cannot start the job" in no_start(trial.GO, code.partition(":")[2])[0]


# ================================================================== the review of rc104 (FIX FIRST), by its numbers
# ------------------------------------------------------------------ 1: the leave fails closed
@pytest.mark.parametrize("runs, posting", [
    (None, None), (None, "true"), ("true", None), ("", "true"), ("true", ""), ("yes", "true"), ("true", "yes"),
    ("TRUE", "true"), ("true", "1"), ("{}", "true"), ("false", "true"), ("true", "false")])
def test_a_bot_whose_mode_is_not_recorded_as_dry_gets_no_test_drafts(desk, monkeypatch, runs, posting):
    """A blank database whose start could not write its mode showed the button: the bot's setting stood in for the
    missing run mode (dry by default), and a missing posting mode was not "false"."""
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True)
    for key, value in ((control.RUNS_DRY_KEY, runs), (POSTS_ONLY_PROMOTED_KEY, posting)):
        if value is not None:
            desk.set_setting(key, value)
    assert not trial.allowed(desk) and trial.ASK + ":" not in _codes(week.screen(desk, SUNDAY)[1])
    only = trial.DRY_ONLY[1:]
    assert only in trial.answer(desk, trial.ASK, "", None, SUNDAY)[0]
    started = []
    assert only in trial.answer(desk, trial.GO, "any", lambda: started.append(1), SUNDAY)[0] and not started
    with pytest.raises(operator_jobs.Refusal, match="only on a bot whose runs are dry runs"):
        trial.job(desk, SUNDAY)
    assert trial.BUTTON not in [b for row in trial.shown(desk)[1] for b in row]


def test_a_database_that_cannot_be_read_gives_no_leave(desk, monkeypatch):
    _dry(desk)
    assert trial.allowed(desk)
    monkeypatch.setattr(type(desk), "get_setting", lambda self, *a, **k: (_ for _ in ()).throw(OSError("locked")))
    assert not trial.allowed(desk)


# ------------------------------------------------------------------ 2: a daemon that stops in order says so at once
def test_a_daemon_that_stops_in_order_takes_its_passes_times_away(desk, monkeypatch):
    feed_switch.planner_starts()
    feed_switch.beat(desk, "text", SUNDAY)
    feed_switch.beat(desk, "photo", SUNDAY)
    feed_switch.planner_stops(desk)
    assert not feed_switch._here and not feed_switch.planner_runs(desk, SUNDAY + timedelta(minutes=1))
    assert feed_switch.last_pass(desk, "text") == (None, "") == feed_switch.last_pass(desk, "photo")
    assert "The next one" not in feed_switch.screen(desk, "text")[0]
    monkeypatch.setattr(type(desk), "set_setting", lambda self, *a, **k: (_ for _ in ()).throw(OSError("locked")))
    feed_switch.planner_stops(desk)                       # never stops a stop
    stop = inspect.getsource(day.main.main).split('log.info("Daemon stopped.")')[1][:400]
    assert "planner_stops(coordinator.db)" in stop        # where the daemon's scheduler ends (Ctrl+C, an exit)


# ------------------------------------------------------------------ 6, 7: the words of the empty week and the question
def test_the_last_pass_s_reason_comes_before_the_episodes(desk, models, clock):
    """No day left is the reason, whether or not an episode is published: a date in history needs none."""
    ft.plan_drafts(desk, SUNDAY)
    with desk._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'cancelled'")
        conn.execute("UPDATE runs SET status = 'simulated'")
    ft.plan_drafts(desk, SUNDAY)
    text = week.screen(desk, SUNDAY)[0]
    assert "Text posts: no day left this week is free for one." in text and "No episode is published" not in text


def test_a_pass_that_broke_is_said_in_a_sentence_of_its_own(desk, models, clock):
    feed_switch.beat(desk, "text", SUNDAY, ft.BROKEN)
    text = week.screen(desk, SUNDAY)[0]
    assert "Text posts: of an error" not in text
    assert ("Text posts: the last planning pass stopped on an error in the bot (its log has the details); the next "
            "pass tries again within half an hour.") in text


def test_no_planner_is_said_in_plain_words_and_the_question_does_not_contradict_itself(desk):
    assert "daemon" not in feed_switch.NO_PLANNER and "Start the bot with its schedule" in feed_switch.NO_PLANNER
    feed_switch.choose(desk, "text", False)
    text = feed_switch.answer(desk, "v2.feedask", "text")[0]
    assert "nothing is being drafted" not in text
    assert text.index("Once drafts are written, you review each one. Nothing posts by itself.") < text.index(
        feed_switch.NO_PLANNER)
    feed_switch.beat(desk, "text", datetime.now(UTC))     # where drafts are written, the question is rc103's
    assert feed_switch.answer(desk, "v2.feedask", "text")[0].endswith(
        "The drafts for the rest of this week are written within half an hour, and each Sunday those of the next "
        "week. You review each one. Nothing posts by itself.")


# ------------------------------------------------------------------ 8: a pass that raises leaves its time and reason
def test_a_pass_that_raises_before_it_notes_itself_is_noted(desk, models, clock, caplog):
    feed_switch.beat(desk, "photo", SUNDAY)
    assert "The first drafts are written at the next planning pass" in week.screen(desk, SUNDAY)[0]
    with caplog.at_level(logging.INFO, logger=PLAN_LOG):
        ft.daemon_pass(desk, ft.TEXT_LANE, lambda: (_ for _ in ()).throw(RuntimeError("no such table")), SUNDAY)
    assert feed_switch.last_pass(desk, "text") == (SUNDAY, ft.BROKEN)
    said = [r.getMessage() for r in caplog.records]
    assert any("Facebook text posts could not be planned: no such table" in x for x in said)
    assert any("0 slot(s) looked at, 0 draft(s) written, because of an error in the bot" in x for x in said)
    text = week.screen(desk, SUNDAY)[0]
    assert "The first drafts are written" not in text and "the last planning pass stopped on an error" in text
    made = []
    ft.daemon_pass(desk, ft.TEXT_LANE, lambda: made.append(ft.plan_drafts(desk, SUNDAY)), SUNDAY)   # the next one
    assert len(made[0]) == 5 and feed_switch.last_pass(desk, "text") == (SUNDAY, "")
    desk.set_setting(control.PAUSED_KEY, "true")
    ft.daemon_pass(desk, ft.TEXT_LANE, lambda: made.append(1), SUNDAY + timedelta(minutes=30))      # not begun
    assert len(made) == 1 and feed_switch.last_pass(desk, "text")[0] == SUNDAY + timedelta(minutes=30)
    source = inspect.getsource(day.main.main)
    assert source.count("fb_text_post.daemon_pass(coordinator.db, fb_text_post.") == 2
    assert "could not be planned" not in source           # the daemon's two jobs are that one function
