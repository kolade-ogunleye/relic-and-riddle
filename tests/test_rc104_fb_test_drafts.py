"""rc104: the Facebook posts' screens say why they are empty, and a dry-run bot can write test drafts.

A bot run without the daemon showed "Text posts: on" and "The next one: ..." while nothing wrote a draft and the log
said nothing. The planner now leaves one line in the log and its time (feed_switch.beat); the screens say what holds
the drafts back; and 🧪 Draft now (test) writes drafts that are no posts (src/fb_text_trial.py). The desk, the stand-in
models and the clock are tests/test_rc100_daily_text.py's; nothing reaches a network."""
import inspect
import json
import logging
import threading
from datetime import UTC, datetime, timedelta

import pytest
import test_rc100_daily_text as day

from src import config, control, fb_text_post as ft, fb_text_supply as supply, fb_text_trial as trial
from src import fb_text_week as week, feed_budget, feed_reader, feed_switch, free_llm, job_names, llm, operator_jobs
from src import ops, script_engine, telegram_ui
from src.free_llm import structured as _structured_writer
from src.posting_view import POSTS_ONLY_PROMOTED_KEY

desk, models, clock = day.desk, day.models, day.clock
SUNDAY, MONDAY, _codes, _dates, ENTRY = day.SUNDAY, day.MONDAY, day._codes, day._dates, day.ENTRY
PLAN_LOG = "src.fb_text_post"


@pytest.fixture(autouse=True)
def no_planner_here(monkeypatch):
    monkeypatch.setattr(feed_switch, "_here", False)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)


def _dry(db, dry=True):
    from types import SimpleNamespace

    control.record_run_mode(db, dry)
    day.main.record_posting_mode(SimpleNamespace(db=db, only_promoted=dry))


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
        text, rows = trial.answer(desk, trial.GO, "any", lambda week: started.append(1), SUNDAY)
        assert "only on a bot whose runs are dry runs" in text and not started
        with pytest.raises(operator_jobs.Refusal):
            trial.job(desk, SUNDAY)


def test_the_first_tap_says_what_it_does_and_costs_and_the_confirmation_is_used_once(dry):
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": 1.5}))
    text, rows = trial.answer(dry, trial.ASK, "", None, SUNDAY)
    assert "Write 3 test drafts now?" in text and "never booked, never posted" in text
    assert "at most what is left of it, $6.50 ($1.50 of $8.00 used)" in text and "the test stops there" in text
    assert "tried again from another topic, up to 3 drafts for a day: 3 days can cost up to 9 drafts" in text
    started = []
    code = next(c for c in _codes(rows) if c.startswith(trial.GO + ":")).partition(":")[2]
    assert trial.answer(dry, trial.GO, code, started.append, SUNDAY) is None
    assert started == [feed_budget.week_of(SUNDAY)]
    assert "used or ran out" in trial.answer(dry, trial.GO, code, started.append, SUNDAY)[0]
    assert started == [feed_budget.week_of(SUNDAY)] and not dry.models.prompts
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
    assert _codes(rows) == [trial.ASK + ":show", "v2.week:", "cdash:"]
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
    assert "Test drafts: 1 written" in text
    assert text.count("every finished episode&#x27;s topic is told within 7 days of this day") == 2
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
        ft._planning.release() if len(calls) == 4 else None))     # the planning pass ends while the job waits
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
                                          run_actions={trial.GO: lambda week: started.append(1)})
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
def _cancel():
    raise operator_jobs.JobCancelled("x")


def _paid(monkeypatch, tokens=1000):
    """Each draft's writing costs something, counted as a model's call is (ops.record_llm_call)."""
    real, model = ft.write_copy, next(iter(llm.MODEL_PRICES))

    def write(*a, **k):
        ops.record_llm_call("fb_text_post", model, 0.1, tokens, tokens)
        return real(*a, **k)
    monkeypatch.setattr(ft, "write_copy", write)
    return feed_budget.equivalent(model, tokens, tokens)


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
    assert only in trial.answer(desk, trial.GO, "any", started.append, SUNDAY)[0] and not started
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


# ------------------------------------------------------------------ 3: what was paid for is kept
def test_a_cancel_keeps_the_days_that_were_finished(dry, monkeypatch):
    real, n = ft.write_copy, []
    monkeypatch.setattr(ft, "write_copy", lambda *a, **k: _cancel() if n else n.append(1) or real(*a, **k))
    with pytest.raises(operator_jobs.JobCancelled):
        trial.job(dry, SUNDAY)
    held = json.loads(dry.get_setting(trial.STORE))
    assert len(held["drafts"]) == 1 and held["drafts"][0]["text"] and not ft._planning.locked()
    assert "TEST · " in trial.shown(dry)[0] and day.QUESTION in trial.shown(dry)[0]
    assert "finished are kept" in job_names.KEEPS[trial.RESOURCE]
    assert trial.SEE in [b for row in trial.ask(dry, SUNDAY)[1] for b in row]


def test_a_test_that_writes_nothing_leaves_the_drafts_before_it(dry, monkeypatch):
    trial.job(dry, SUNDAY)
    first = json.loads(dry.get_setting(trial.STORE))
    assert len(first["drafts"]) == 3 and "kept" not in first
    dry.models.down = True
    text, rows = trial.job(dry, SUNDAY)                              # an outage: nothing new
    held = json.loads(dry.get_setting(trial.STORE))
    assert held["kept"] == {"made_at": first["made_at"], "drafts": first["drafts"]}
    assert "Test drafts: 0 written" in text and "The 3 test drafts written " in text and " are kept." in text
    assert [trial.SEE] in rows
    shown = trial.shown(dry)[0]
    assert "Kept from the test of " in shown and shown.count(day.QUESTION) == 3 and shown.count("No draft, ") == 3
    trial.job(dry, SUNDAY)                                           # and a second one: still those
    assert json.loads(dry.get_setting(trial.STORE))["kept"]["drafts"] == first["drafts"]
    real, n = ft.write_copy, []
    monkeypatch.setattr(ft, "write_copy", lambda *a, **k: _cancel() if not n.append(1) else None)
    with pytest.raises(operator_jobs.JobCancelled):                  # cancelled before its first day was done
        trial.job(dry, SUNDAY)
    assert json.loads(dry.get_setting(trial.STORE))["kept"]["drafts"] == first["drafts"]
    monkeypatch.setattr(ft, "write_copy", real)
    dry.models.down = False
    trial.job(dry, SUNDAY)                                           # something new takes their place
    last = json.loads(dry.get_setting(trial.STORE))
    assert "kept" not in last and len(last["drafts"]) == 3 and last["made_at"] != first["made_at"]
    assert "Kept from" not in trial.shown(dry)[0]


# ------------------------------------------------------------------ 4: a result without a draft leads to its reasons
def test_a_result_without_a_draft_names_the_failed_rules_and_leads_to_them(dry):
    dry.models.scores = [{"pulls": 1}] * 40
    text, rows = trial.job(dry, SUNDAY)
    assert "Test drafts: 0 written" in text and _codes(rows) == [trial.ASK + ":show", "v2.week:", "cdash:"]
    assert text.count("failed the checks: second reader: pulls to the last line 1/5 (at least 4 each)") == 3
    shown = trial.shown(dry)[0]
    assert shown.count("• second reader: pulls to the last line 1/5") == 3 and "<b>Fact " in shown
    assert shown.count("Second reader: ") == 3 and "pulls to the last line 1/5" in shown
    long = {"slot": SUNDAY.isoformat(), "why": "x", "problems": ["a " * 80, "b", "c", "d"]}
    assert trial._brief(long).endswith("…; b; and 2 more") and len(trial._brief(long)) < 2 * trial.BRIEF_CHARS
    dry.models.down = True                                # nothing to show: no button to nothing
    with dry._conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (trial.STORE,))
    assert _codes(trial.job(dry, SUNDAY)[1]) == ["v2.week:", "cdash:"]


# ------------------------------------------------------------------ 5: a cancel is a cancel
def test_a_cancel_heard_while_waiting_for_its_turn_is_no_error(dry, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(trial, "checkpoint", lambda: calls.append(1) or (_cancel() if len(calls) > 1 else None))
    ft._planning.acquire()                                # a planning pass is writing
    try:
        with caplog.at_level(logging.ERROR, logger="src.fb_text_trial"), pytest.raises(operator_jobs.JobCancelled):
            trial.job(dry, SUNDAY)
    finally:
        ft._planning.release()
    assert len(calls) == 2 and not caplog.records and not dry.models.prompts
    assert dry.get_setting(trial.STORE) in (None, "")    # no day was done, and none is said to have failed


def test_a_cancel_is_heard_between_the_writer_and_the_second_reader(dry, monkeypatch, caplog):
    monkeypatch.setattr(trial, "checkpoint", lambda: _cancel() if dry.models.prompts else None)
    with caplog.at_level(logging.ERROR, logger="src.fb_text_trial"), pytest.raises(operator_jobs.JobCancelled):
        trial.job(dry, SUNDAY)
    assert len(dry.models.prompts) == 1 and not dry.models.reads and not caplog.records
    assert not ft._planning.locked()


def test_a_post_s_writing_hears_nothing_between_its_steps(desk, models, monkeypatch):
    """The planner's drafts are written as before: the ear is the test drafts' job's alone."""
    monkeypatch.setattr(trial, "checkpoint", _cancel)
    assert ft._between.get()() is None
    assert len(ft.plan_drafts(desk, SUNDAY)) == 5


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


# ------------------------------------------------------------------ 9: what it costs, before and while it runs
def test_the_job_s_own_spend_is_what_it_added_to_the_week_s_counter(dry, monkeypatch):
    each = _paid(monkeypatch)
    seen = []
    real = ft.write_copy
    monkeypatch.setattr(ft, "write_copy", lambda *a, **k: seen.append(trial.spent_by(a[0])) or real(*a, **k))
    jobs = operator_jobs.Jobs(dry)
    began = datetime.now(UTC).isoformat()
    jobs.active["k"] = ({"id": "k", "title": "Writing test drafts", "resource": trial.RESOURCE, "state": "running",
                         "running_at": began}, threading.Event())
    trial.job(dry, SUNDAY)
    assert seen == pytest.approx([0, each, 2 * each])     # while it runs: the days so far
    added = feed_budget.spent(dry, SUNDAY)
    assert added == pytest.approx(3 * each) and trial.spent_by(dry) == pytest.approx(added)
    assert jobs.stakes("k")["spent"] == pytest.approx(added) and dry.spend_since(began) == 0
    jobs.active["k"][0]["resource"] = "source-check"      # any other job: as before
    assert jobs.stakes("k")["spent"] == 0
    dry.models.down = True
    trial.job(dry, SUNDAY)                                # each job counts from nothing
    assert trial.spent_by(dry) == pytest.approx(3 * each) and feed_budget.spent(dry, SUNDAY) == pytest.approx(6 * each)


# ------------------------------------------------------------------ 10: each draft asks the time anew
def _monday_after_first_read(monkeypatch):
    now = [SUNDAY]
    read = ft.second_read

    def finish(*args, **kwargs):
        result = read(*args, **kwargs)
        now[0] = SUNDAY + timedelta(days=1)
        return result

    monkeypatch.setattr(ft, "second_read", finish)
    return lambda: now[0]


def test_a_job_that_waits_past_monday_needs_fresh_consent_for_the_new_week(dry, monkeypatch):
    each = _paid(monkeypatch)
    old = {"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD - 0.5 * each}     # one more draft fills the old week
    dry.set_setting(feed_budget.SPENT, json.dumps(old))
    monday = SUNDAY + timedelta(days=1)
    text, _ = trial.job(dry, _monday_after_first_read(monkeypatch))
    assert "Test drafts: 1 written" in text and "week changed" in text
    assert feed_budget.spent(dry, SUNDAY) == pytest.approx(round(old["usd"] + each, 4))
    assert feed_budget.spent(dry, monday) == 0
    with pytest.raises(operator_jobs.Refusal, match="week changed"):
        trial.job(dry, monday, confirmed_week=feed_budget.week_of(SUNDAY))
    code = next(c for c in _codes(trial.ask(dry, monday)[1]) if c.startswith(trial.GO + ":"))
    weeks = []
    assert trial.answer(dry, trial.GO, code.partition(":")[2], weeks.append, monday) is None
    trial.job(dry, monday, confirmed_week=weeks[0])
    assert feed_budget.spent(dry, monday) > 0
    dry.set_setting(feed_budget.SPENT, json.dumps(old))
    text, _ = trial.job(dry, SUNDAY)                      # the same week throughout: the limit holds
    assert "Test drafts: 1 written" in text and text.count("no draft, because this week") == 2


# ------------------------------------------------------------------ 11, S3: who read it, and what it answered
def _served(monkeypatch, models, writer, reader):
    """The stand-in models answer under a name, as the real ones do (llm.note_served)."""
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: llm.note_served(writer) or models.write(*a, **k))

    def call(system, prompt, schema, **kw):
        if schema is feed_reader.ReaderReport:
            llm.note_served(reader)
        return models.call(system, prompt, schema, **kw)
    monkeypatch.setattr(free_llm, "call", call)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: False)


def test_the_draft_names_the_reader_s_model_and_whether_it_wrote(dry, monkeypatch):
    monkeypatch.setattr(trial, "MOST", 1)
    _served(monkeypatch, dry.models, "writer-model", "reader-model")
    trial.job(dry, SUNDAY)
    kept = json.loads(dry.get_setting(trial.STORE))["drafts"][0]["reader"]
    assert kept["by"] == "reader-model" and kept["own"] is False
    assert "The second reader was reader-model: another model than the writer&#x27;s." in trial.shown(dry)[0]
    _served(monkeypatch, dry.models, "one-model", "one-model")
    trial.job(dry, SUNDAY)
    assert json.loads(dry.get_setting(trial.STORE))["drafts"][0]["reader"]["own"] is True
    assert ("The second reader was one-model: the writer&#x27;s own model, as no other could be asked."
            in trial.shown(dry)[0])
    monkeypatch.setattr(free_llm, "call", dry.models.call)             # a reader nobody named
    trial.job(dry, SUNDAY)
    assert "The second reader&#x27;s model was not recorded." in trial.shown(dry)[0]
    assert "by" not in json.loads(dry.get_setting(trial.STORE))["drafts"][0]["reader"]


def test_the_reader_s_three_answers_are_its_own(dry, monkeypatch):
    monkeypatch.setattr(trial, "MOST", 1)
    dry.models.scores = [{"humour": True}]                             # no care subject: humour passes, and is said
    trial.job(dry, SUNDAY)
    said = "The second reader also says: humour yes; holds something back no; calls an open question settled no."
    assert said in trial.shown(dry)[0]
    dry.models.scores = [{"holds_back": True, "pretends_an_answer": True}] * 40
    text, _ = trial.job(dry, SUNDAY)                                   # neither passes: each is said as it answered
    shown = trial.shown(dry)[0]
    assert "Test drafts: 0 written" in text and "it holds something back that it never tells" in text
    assert "humour no; holds something back yes; calls an open question settled yes." in shown
    assert feed_reader.flag_words({"true": 5}) == "" and feed_reader.flag_words(None) == ""   # an older record


# ------------------------------------------------------------------ 11, S4: why a day has nothing, each told apart
@pytest.fixture
def one(dry):
    """One finished episode, on Monday."""
    topic = dry.topics[0]
    with dry._conn() as conn:
        conn.execute("UPDATE runs SET status = 'failed' WHERE run_id != ?", (f"run_{topic}",))
    dry.topic, dry.slot = topic, ft.slot_at(MONDAY, dry)
    with supply.dry_runs_count():
        yield dry


def _editorial(db, **said):
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?", (json.dumps(said), db.topic))


def test_a_topic_on_hold_or_spaced_is_said_as_such(one):
    date = ", and the calendar has no usable date in history for this day"
    _editorial(one, sensitivity=[], hold="waiting for a source")
    assert trial._nothing(one, one.slot, []) == "the one episode in turn cannot be told (on hold)" + date
    _editorial(one, sensitivity=["a grave"])
    near = supply.Told("another", MONDAY + timedelta(days=1), ft.DRAFT, {"sensitive": True})
    assert supply.kept_off(one, supply.episodes(one)[0], one.slot, [near])
    assert trial._nothing(one, one.slot, [near]) == (
        "the one episode in turn cannot be told (a sensitive subject too close to another sensitive post)" + date)
    assert supply.offer(one, one.slot, "F1", [near]) is None and supply.offer(one, one.slot, "F1", []) is not None


def test_no_unused_fact_is_told_apart_from_no_fact_to_lead(one, monkeypatch):
    date = ", and the calendar has no usable date in history for this day"
    ids, real = {f["id"] for f in one.sheets[one.topic]["facts"]}, supply.used_ids
    monkeypatch.setattr(supply, "used_ids", lambda *a, **k: ids)
    assert trial._nothing(one, one.slot, []) == (
        "the one episode in turn cannot be told (with no fact left that no Reel or post has told)" + date)
    monkeypatch.setattr(supply, "used_ids", real)
    for f in one.sheets[one.topic]["facts"]:              # one page of a lower tier each: context, never a first fact
        f["evidence"] = [{"url": f["evidence"][0]["url"].replace("en.wikipedia.org", "a-blog.example"), "tier": 3,
                          "quote": f["statement"]}]
    one.sheets[one.topic]["sources"] = [{"title": "A blog", "url": f["evidence"][0]["url"]}     # no publisher named
                                        for f in one.sheets[one.topic]["facts"]]
    assert supply.offer(one, one.slot, "F1", []) is None
    assert trial._nothing(one, one.slot, []) == (
        "the one episode in turn cannot be told (with untold facts whose sources' records name no publisher for a "
        "post to give)" + date)
    for s in one.sheets[one.topic]["sources"]:
        s["title"] = "The Blog: a page"
    assert supply.offer(one, one.slot, "F1", []) is None
    assert trial._nothing(one, one.slot, []) == (
        "the one episode in turn cannot be told (with untold facts, none of them carried by a top source or two "
        "independent ones, as a post's first fact must be)" + date)


def test_a_day_s_reason_counts_each_episode_and_names_a_date_that_was_told(dry, monkeypatch):
    _dates(ENTRY)                                         # Tuesday's date
    with dry._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?",
                     (json.dumps({"sensitivity": [], "hold": "x"}), dry.topics[0]))
    monkeypatch.setattr(supply, "sheet_of", lambda topic: {"facts": []} if topic == dry.topics[1] else {
        "facts": dry.sheets[topic]["facts"][:1], "sources": dry.sheets[topic]["sources"]})
    monkeypatch.setattr(ft, "fresh_facts", lambda db, topic, sheet, used, named=True: [])
    with supply.dry_runs_count():
        why = trial._nothing(dry, ft.slot_at(MONDAY + timedelta(days=1), dry), [])
    assert why == ("none of the 8 episodes in turn can be told (1 on hold, 1 without a fact sheet, 6 with no fact left "
                   "that no Reel or post has told), and the calendar's date in history for this day was told before "
                   "or is a sensitive subject too close to another")
    assert set(trial.NOTHING) == {trial.HOLD, trial.SPACED, trial.NO_SHEET, trial.TOLD, trial.NO_NAME, trial.NO_LEAD,
                                  trial.NO_FORMAT}


# ------------------------------------------------------------------ 11, S9 to S12: the rules, on the test path
def _writes(monkeypatch, change):
    """The writer's draft, changed before it is checked."""
    real = day._good

    def good(prompt):
        draft = real(prompt)
        change(draft)
        return draft
    monkeypatch.setattr(day, "_good", good)


def _failed_on(db):
    """(the result's text, every rule the one day's last draft failed) of a test of one day."""
    text, _ = trial.job(db, SUNDAY)
    held = json.loads(db.get_setting(trial.STORE))["drafts"]
    assert len(held) == 1
    return text, "\n".join(held[0].get("problems") or [])


@pytest.fixture
def one_day(dry, monkeypatch):
    monkeypatch.setattr(trial, "MOST", 1)
    return dry


@pytest.mark.parametrize("where, words", [("QUESTION", "Tell us in the comments what you think?"),
                                          ("QUESTION", "Thoughts?"),
                                          ("FEELING", "You won't believe what the masons hid next.")])
def test_s9_bait_is_refused_in_a_test_draft(one_day, monkeypatch, where, words):
    monkeypatch.setattr(day, where, words)
    text, problems = _failed_on(one_day)
    assert "Test drafts: 0 written" in text and "engagement bait or clickbait" in problems
    assert "engagement bait or clickbait" in trial.shown(one_day)[0]


def test_s9_a_genuine_question_passes(one_day, monkeypatch):
    monkeypatch.setattr(day, "QUESTION", "Would you have restored it?")
    text, problems = _failed_on(one_day)
    assert "Test drafts: 1 written" in text and not problems
    assert "Would you have restored it?" in json.loads(one_day.get_setting(trial.STORE))["drafts"][0]["text"]


@pytest.mark.parametrize("subject", ["a death word in the facts", "a topic nobody assessed"])
def test_s10_a_care_subject_gets_no_line_of_feeling_or_humour(one_day, monkeypatch, subject):
    if subject.startswith("a death"):
        for sheet in one_day.sheets.values():
            for f in sheet["facts"]:
                f["statement"] = f["statement"].rstrip(".") + " of the dead."
                f["evidence"][0]["quote"] = f["statement"]
    else:
        with one_day._conn() as conn:
            conn.execute("UPDATE topics SET editorial_json = '{}'")
    text, problems = _failed_on(one_day)
    kept = json.loads(one_day.get_setting(trial.STORE))["drafts"][0]
    assert "Test drafts: 1 written" in text and kept["care"] and day.FEELING not in kept["text"]
    assert "NEEDS CARE" in one_day.models.prompts[0] and "⚠️ Needs care: " in trial.shown(one_day)[0]
    assert ("deaths" in kept["care"]) == subject.startswith("a death")
    assert (supply.UNASSESSED in kept["care"]) != subject.startswith("a death")
    good = day._good
    _writes(monkeypatch, lambda d: d.paragraphs.insert(-1, ft._Paragraph(sentences=[ft._Sentence(text=day.FEELING)])))
    text, problems = _failed_on(one_day)                               # a line of feeling all the same: refused
    assert "Test drafts: 0 written" in text and "only the question may cite no fact" in problems
    monkeypatch.setattr(day, "_good", good)
    one_day.models.scores = [{"humour": True}] * 40                    # the reader finds humour in it: refused
    text, problems = _failed_on(one_day)
    assert "Test drafts: 0 written" in text and "humour on a subject that needs care" in problems


@pytest.mark.parametrize("words, rule", [
    ("Would you have stayed? Or walked away?", "more than one question"),
    ("Would you have kept all 12 of them?", "cannot be the question (it has a number or date)"),
    ("Would you " + "really and truly " * 8 + "have stayed?", "cannot be the question (over 24 words)"),
    ("You would have walked away.", "it does not end with a question")])
def test_s11_the_ending_is_one_genuine_question(one_day, monkeypatch, words, rule):
    monkeypatch.setattr(day, "QUESTION", words)
    text, problems = _failed_on(one_day)
    assert "Test drafts: 0 written" in text and rule in problems


def test_s11_s12_a_draft_that_passes_has_one_short_question_and_a_first_line_from_a_fact(one_day):
    text, problems = _failed_on(one_day)
    body = json.loads(one_day.get_setting(trial.STORE))["drafts"][0]["text"]
    assert "Test drafts: 1 written" in text and body.count("?") == 1
    asked = next(line for line in body.splitlines() if line.endswith("?"))
    assert asked == day.QUESTION and len(asked.split()) <= ft.QUESTION_WORDS and not any(c.isdigit() for c in asked)
    assert body.split(asked)[1].strip().count("\n") == 0               # after it only the line of its sources
    first = body.splitlines()[0]
    assert len(first) <= ft.FIRST_LINE_MAX and first.rstrip(".") in "".join(
        f["statement"] for sheet in one_day.sheets.values() for f in sheet["facts"])


@pytest.mark.parametrize("change, rule", [
    (lambda d: setattr(d.paragraphs[0].sentences[0], "text",
                       d.paragraphs[0].sentences[0].text.rstrip(".") + ", as the old survey of the fort says" * 3
                       + "."), "at most 110 sit above the fold"),
    (lambda d: setattr(d.paragraphs[0].sentences[0], "fact_ids", []), "line 1 cites no fact")])
def test_s12_the_first_line_is_short_and_cites_a_fact(one_day, monkeypatch, change, rule):
    _writes(monkeypatch, change)
    text, problems = _failed_on(one_day)
    assert "Test drafts: 0 written" in text and rule in problems
    assert rule in trial.shown(one_day)[0]


def test_finished_drafts_keep_one_home_on_the_real_job_panel_and_never_replay(dry):
    """A background job does not pass through the navigation wrapper of the page that started it."""
    from src.telegram_bot import TelegramApprovalBot

    calls = []
    bot = TelegramApprovalBot(db=dry, bot_token="123:example", chat_id="555", approver_ids={"555"})
    bot.DRAIN_SECONDS = 90  # allow the background test worker to finish under load before inspecting its panel

    def record(method, **kwargs):
        calls.append((method, kwargs.get("data") or {}))
        return {"message_id": 900 + len(calls)}

    bot._api = record

    def start(week):
        bot.start_operator_job("Writing test drafts", lambda: trial.job(dry, SUNDAY),
                               resource=trial.RESOURCE, late=True, subject="up to 3 Facebook text posts")

    handle = control.make_command_handler(dry, lambda: None, lambda *a: "", run_actions={trial.GO: start})
    bot.show_dashboard("home", [[telegram_ui.HOME]])
    panel = int(dry.get_setting("telegram_dashboard_id"))

    def tap(n, code):
        bot._process_update({"update_id": n, "callback_query": {
            "id": str(n), "data": code, "from": {"id": 555},
            "message": {"message_id": panel, "chat": {"id": 555}}}}, handle)
        bot.drain()
        reply = next(data for method, data in reversed(calls) if method in {"sendMessage", "editMessageText"})
        rows = json.loads(reply.get("reply_markup") or "{}").get("inline_keyboard", [])
        return reply["text"], _codes(rows)

    assert trial.ASK + ":" in tap(1, "v2.week:")[1]
    _, confirmation = tap(2, trial.ASK + ":")
    assert confirmation.count("cdash:") == 1
    go = next(code for code in confirmation if code.startswith(trial.GO + ":"))
    text, result = tap(3, go)
    assert "Test drafts: 3 written" in text
    assert trial.ASK + ":show" in result and result.count("v2.week:") == 1
    assert result.count("cdash:") == 1
    tap(4, go)
    assert len(dry.models.prompts) == 3 and _rows(dry) == 0
    assert tap(5, trial.ASK + ":show")[1].count("cdash:") == 1


@pytest.mark.parametrize("stop_at", [1, 2, 3, 5, 6])
def test_cancelling_a_model_call_never_starts_the_next_charge(dry, monkeypatch, stop_at):
    from src import trace_check

    calls, stop = [], threading.Event()

    def trace(owner, name, label):
        original = getattr(owner, name)

        def call(*args, **kwargs):
            calls.append(label)
            result = original(*args, **kwargs)
            if len(calls) == stop_at:
                stop.set()
            return result
        monkeypatch.setattr(owner, name, call)

    trace(script_engine, "_structured", "writer")
    trace(trace_check, "check", "trace")
    trace(trace_check, "evidence_check", "evidence")
    trace(ft, "second_read", "reader")
    with pytest.raises(operator_jobs.JobCancelled), operator_jobs.cancellable(stop):
        trial.job(dry, SUNDAY)
    assert calls == (["writer", "trace", "evidence", "reader"] * 2)[:stop_at]
    assert not ft._planning.locked() and _rows(dry) == 0


def test_failed_meter_write_blocks_the_remaining_days_and_another_test(dry, monkeypatch):
    each = _paid(monkeypatch)
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": "2026-12-28", "usd": feed_budget.WEEKLY_USD - each / 2}))
    save, failed = dry.set_setting, []

    def lose_once(key, value):
        if key == feed_budget.SPENT and not failed:
            failed.append(True)
            raise OSError("cannot save total")
        save(key, value)
    monkeypatch.setattr(dry, "set_setting", lose_once)
    with pytest.raises(operator_jobs.Refusal, match="cost"):
        trial.job(dry, SUNDAY)
    assert failed and len(dry.models.prompts) == 1
    assert trial.spent_by(dry) == pytest.approx(each)
    assert not ft._planning.locked() and _rows(dry) == 0
    with pytest.raises(operator_jobs.Refusal, match="cost"):
        trial.job(dry, SUNDAY)
    assert len(dry.models.prompts) == 1


def test_a_previous_dry_session_cannot_authorize_a_new_live_session_on_write_failure(dry, monkeypatch):
    from types import SimpleNamespace

    assert trial.allowed(dry)

    def failed(*args, **kwargs):
        raise OSError("database busy")
    with monkeypatch.context() as fail:
        fail.setattr(dry, "set_setting", failed)
        control.record_run_mode(dry, False)
        day.main.record_posting_mode(SimpleNamespace(db=dry, only_promoted=False))
    assert dry.get_setting(POSTS_ONLY_PROMOTED_KEY) == dry.get_setting(control.RUNS_DRY_KEY) == "true"
    assert not trial.allowed(dry)
    with pytest.raises(operator_jobs.Refusal):
        trial.job(dry, SUNDAY)
    assert not dry.models.prompts


def test_the_price_confirmation_cannot_cross_the_week_boundary(dry):
    monday = SUNDAY + timedelta(days=1)
    code = next(c for c in _codes(trial.ask(dry, SUNDAY)[1]) if c.startswith(trial.GO + ":"))
    started = []
    text, _ = trial.answer(dry, trial.GO, code.partition(":")[2], started.append, monday)
    assert not started and "week" in text and not dry.models.prompts


def test_a_trial_cannot_consume_the_following_weeks_budget(dry, monkeypatch):
    each = _paid(monkeypatch)
    text, _ = trial.job(dry, _monday_after_first_read(monkeypatch))
    assert "Test drafts: 1 written" in text and "week" in text
    assert len(dry.models.prompts) == 1
    assert feed_budget.spent(dry, SUNDAY) == pytest.approx(each)
    assert feed_budget.spent(dry, SUNDAY + timedelta(days=1)) == 0


@pytest.mark.parametrize("bad", ["bad json", "{}", "false", "", '{"week":"2026-12-28","usd":false}',
                                  '{"week":"2026-12-28","usd":-1}', '{"week":"2026-12-28","usd":NaN}',
                                  '{"week":"2026-12-29","usd":1}', '{"week":"2027-01-04","usd":1}'])
def test_a_test_draft_cannot_overwrite_an_uncertain_or_future_total(dry, bad):
    dry.set_setting(feed_budget.SPENT, bad)
    with pytest.raises(operator_jobs.Refusal, match="cost"):
        trial.job(dry, SUNDAY)
    assert dry.get_setting(feed_budget.SPENT) == bad and not dry.models.prompts


def test_a_missing_start_record_stops_even_the_first_test_charge(dry, monkeypatch):
    original = dry.set_setting

    def reject(key, value):
        if key == feed_budget.PENDING_TEST:
            raise OSError("interrupted")
        original(key, value)

    monkeypatch.setattr(dry, "set_setting", reject)
    with pytest.raises(operator_jobs.Refusal, match="cost"):
        trial.job(dry, SUNDAY)
    assert not dry.models.prompts and not ft._planning.locked()


@pytest.mark.parametrize("bad", [None, -1, float("nan"), float("inf")])
def test_an_unpriced_request_stops_before_the_next_call_and_keeps_a_restart_marker(dry, monkeypatch, bad):
    from src import trace_check

    original = script_engine._structured
    calls = []

    def writer(*args, **kwargs):
        calls.append("writer")
        result = original(*args, **kwargs)
        ops.record_llm_call("fb_text_post", "unpriced", 0.1, 3, 4)
        return result

    def unreliable(*args):
        if bad is None:
            raise ValueError("unpriced")
        return bad

    monkeypatch.setattr(script_engine, "_structured", writer)
    monkeypatch.setattr(feed_budget, "equivalent", unreliable)
    monkeypatch.setattr(trace_check, "check", lambda *_: calls.append("trace"))
    for _ in range(2):
        with pytest.raises(operator_jobs.Refusal, match="cost"):
            trial.job(dry, SUNDAY)
    assert calls == ["writer"] and dry.get_setting(feed_budget.PENDING_TEST) == feed_budget.week_of(SUNDAY)
    assert not ft._planning.locked() and _rows(dry) == 0


def test_the_live_callback_keeps_the_week_authorized_on_the_operator_screen(dry, monkeypatch):
    from types import SimpleNamespace

    jobs = []
    seen = []
    bot = SimpleNamespace(start_operator_job=lambda title, task, **kwargs: jobs.append(task))
    start = day.main._fb_test_drafts(dry, bot)
    code = next(c for c in _codes(trial.ask(dry, SUNDAY)[1]) if c.startswith(trial.GO + ":"))
    assert trial.answer(dry, trial.GO, code.partition(":")[2], start, SUNDAY) is None
    monkeypatch.setattr(trial, "job", lambda db, *, confirmed_week: seen.append((db, confirmed_week)))
    assert len(jobs) == 1 and not seen
    jobs[0]()
    assert seen == [(dry, feed_budget.week_of(SUNDAY))]


@pytest.mark.parametrize("scenario", ["reader", "outage"])
@pytest.mark.parametrize("why", ["cancel", "price", "week", "allow"])
def test_a_second_model_needs_its_own_confirmation_check(dry, monkeypatch, scenario, why):
    calls, stop, now = [], threading.Event(), [SUNDAY]
    monkeypatch.setattr(trial, "MOST", 1)
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", ["another-model"])
    _served(monkeypatch, dry.models, "gemini-3.7-flash", "gemini-3.8-flash")
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    monkeypatch.setattr(free_llm, "enabled", lambda: True)

    def first(system, prompt, schema, **kwargs):
        if schema is not feed_reader.ReaderReport:
            return dry.models.call(system, prompt, schema, **kwargs)
        calls.append("first")
        llm.note_served("gemini-3.8-flash")
        if why == "cancel":
            stop.set()
        elif why == "price":
            monkeypatch.setattr(feed_budget, "equivalent", lambda *args: float("nan"))
            ops.record_llm_call("feed_reader", "unknown", 0.1, 3, 4)
        elif why == "week":
            now[0] += timedelta(days=1)
        if scenario == "outage":
            raise llm.ProviderUnavailable("offline reader")
        return dry.models.call(system, prompt, schema, **kwargs)

    def second(system, prompt, schema, **kwargs):
        calls.append("second")
        llm.note_served("another-model")
        return dry.models.call(system, prompt, schema, **kwargs)

    monkeypatch.setattr(llm, "structured_call", second)
    if scenario == "outage":
        monkeypatch.setattr(free_llm, "structured", first)
        monkeypatch.setattr(free_llm, "call", lambda s, p, schema, **kw: free_llm._call(
            s, p, schema, "checker", "heavy", False, False, {}))
    else:
        monkeypatch.setattr(free_llm, "call", first)
    if why == "allow":
        with operator_jobs.cancellable(stop):
            assert "Test drafts: 1 written" in trial.job(dry, lambda: now[0])[0]
    else:
        with pytest.raises(operator_jobs.JobCancelled if why == "cancel" else operator_jobs.Refusal):
            with operator_jobs.cancellable(stop):
                trial.job(dry, lambda: now[0])
                pytest.fail("the job returned normally before the cancellation context exited")
    assert calls == (["first", "second"] if why == "allow" else ["first"])
    assert not ft._planning.locked() and _rows(dry) == 0


@pytest.mark.parametrize("switch", ["marker", "writer", "trace", "evidence"])
def test_crossing_a_week_does_not_authorize_a_single_extra_charge(dry, monkeypatch, switch):
    from src import trace_check
    calls, now = [], [SUNDAY]
    original = dry.set_setting

    def save(key, value):
        original(key, value)
        if switch == "marker" and key == feed_budget.PENDING_TEST and value:
            now[0] = SUNDAY + timedelta(days=1)

    def trace(owner, name, label):
        real = getattr(owner, name)

        def wrapped(*args, **kwargs):
            calls.append(label)
            ops.record_llm_call("trial", "test", 0.1, 1, 2)
            if label == switch:
                now[0] = SUNDAY + timedelta(days=1)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapped)
    monkeypatch.setattr(feed_budget, "equivalent", lambda *a: 0.25)
    monkeypatch.setattr(dry, "set_setting", save)
    trace(script_engine, "_structured", "writer")
    trace(trace_check, "check", "trace")
    trace(trace_check, "evidence_check", "evidence")
    trace(ft, "second_read", "reader")
    with pytest.raises(operator_jobs.Refusal, match="week"):
        trial.job(dry, lambda: now[0])
    assert calls == ["writer", "trace", "evidence"][:["marker", "writer", "trace", "evidence"].index(switch)]
    assert feed_budget.spent(dry, SUNDAY) == 0.25 * len(calls)
    assert feed_budget.spent(dry, now[0]) == 0 and not dry.get_setting(feed_budget.PENDING_TEST)


@pytest.mark.parametrize("provider", ["gemini", "paid", "claude", "claude_first", "openai", "last_tier"])
def test_dispatch_permission_is_checked_before_reserving_or_sending(provider, monkeypatch):
    from src import claude_first, openai_llm

    def unexpected(*args, **kwargs):
        pytest.fail("a blocked request reached the provider or took a budget reservation")

    monkeypatch.setattr(claude_first, "on", lambda: provider == "claude_first")
    monkeypatch.setattr(claude_first, "hold", unexpected)
    monkeypatch.setattr(free_llm, "_hold", unexpected)
    monkeypatch.setattr(free_llm.gemini, "structured", unexpected)
    monkeypatch.setattr(openai_llm, "_client", unexpected)
    before = ft._between.get()
    with pytest.raises(operator_jobs.JobCancelled), ft.heard_between(_cancel):
        if provider == "gemini":
            free_llm._ask("billed", "s", "p", feed_reader.ReaderReport)
        elif provider == "paid":
            free_llm._ask_billed("s", "p", feed_reader.ReaderReport, "test", "heavy")
        elif provider == "openai":
            openai_llm.structured("s", "p", feed_reader.ReaderReport)
        elif provider == "last_tier":
            monkeypatch.setattr(openai_llm, "structured", unexpected)
            free_llm._openai_takes("s", "p", feed_reader.ReaderReport, "checker", "heavy", [], {})
        else:
            llm._metered(unexpected, "s", "p", 32)("model")
    assert ft._between.get() is before


def test_each_retry_checks_for_cancellation_but_other_jobs_are_unchanged(monkeypatch):
    from src import claude_first
    monkeypatch.setattr(claude_first, "on", lambda: False)
    sent = []
    send = llm._metered(sent.append, "s", "p", 32)
    with ft.heard_between(lambda: _cancel() if sent else None):
        send("first")
        with pytest.raises(operator_jobs.JobCancelled):
            send("again")
    send("other job")
    assert sent == ["first", "other job"]


class _Answered(Exception):
    """End an allowed transport at its last local boundary."""


@pytest.mark.parametrize("prompt", ["prompt", [{"type": "text", "text": "prompt"}]], ids=["text", "image"])
@pytest.mark.parametrize("reason", [operator_jobs.JobCancelled, feed_budget.WeekChanged, None])
def test_a_rejected_thinking_level_needs_permission_for_its_retry(prompt, reason, monkeypatch):
    from types import SimpleNamespace
    from src import gemini

    calls = []

    def permission():
        if calls and reason:
            raise reason()

    def transport(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:
            raise _Answered()
        if isinstance(prompt, str):
            raise gemini.GeminiError("HTTP 400 thinking_level")
        return SimpleNamespace(status_code=400, text="unsupported thinkingLevel")

    monkeypatch.setattr(gemini, "_post", transport)
    monkeypatch.setattr(gemini.requests, "post", transport)
    with ft.heard_between(permission), pytest.raises(reason or _Answered):
        gemini.structured("system", prompt, feed_reader.ReaderReport, model="fake", key="fake", thinking="medium")
    assert len(calls) == (1 if reason else 2)


@pytest.mark.parametrize("reason", [operator_jobs.JobCancelled, feed_budget.WeekChanged])
@pytest.mark.parametrize("where", ["hold", "parse", "research", "research_with_evidence"])
@pytest.mark.parametrize("reserve", [False, True])
def test_a_late_stop_releases_unsent_work_and_prevents_sdk_retries(where, reason, reserve, monkeypatch):
    from types import SimpleNamespace
    from src import claude_first

    calls, reservations, released, settled = [], [], [], []
    stopped = threading.Event()

    def permission():
        if stopped.is_set():
            raise reason()

    def hold(amount):
        reservations.append(amount)
        if where == "hold":
            stopped.set()
        return "reserved"

    def transport(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1 and "fallbacks" in kwargs and where != "hold":
            stopped.set()
            raise TypeError("unsupported keyword argument fallbacks")
        raise _Answered()

    def setup(*args):
        if not reserve and where == "hold":
            stopped.set()  # similarly, the SDK options can take time to prepare
        return {"fallbacks": "default"}

    endpoint = SimpleNamespace(parse=transport, create=transport)
    monkeypatch.setattr(claude_first, "on", lambda: reserve)
    monkeypatch.setattr(claude_first, "hold", hold)
    monkeypatch.setattr(claude_first, "release", released.append)
    monkeypatch.setattr(claude_first, "settle", lambda *args: settled.append(args))
    monkeypatch.setattr(llm, "_client", lambda: SimpleNamespace(beta=SimpleNamespace(messages=endpoint)))
    monkeypatch.setattr(llm, "_model_kwargs", setup)
    monkeypatch.setattr(llm, "_first_request", lambda send, models: (send("stub"), "stub"))
    with ft.heard_between(permission), pytest.raises(reason):
        if where in ("research", "research_with_evidence"):
            getattr(llm, where)("system", "prompt", web_search_uses=1)
        else:
            llm.structured_call("system", "prompt", feed_reader.ReaderReport)
    assert len(calls) == (0 if where == "hold" else 1)
    assert len(reservations) == int(reserve)
    assert released == (["reserved"] if reserve else [])
    assert not settled


@pytest.mark.parametrize("variant", ["empty", "cancel", "monday", "answered", "estimated", "stale"])
def test_each_billed_attempt_counts_once_and_cannot_fund_an_extra_draft(dry, monkeypatch, variant):
    from contextlib import nullcontext
    from src import claude_first, gemini, provider_status

    now, attempts, billed, logical, stop = [SUNDAY], [], [], [], threading.Event()
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": feed_budget.week_of(SUNDAY), "usd": 7.80}))
    monkeypatch.setattr(trial, "MOST", 2)
    monkeypatch.setattr(feed_budget, "equivalent", lambda model, i, o: (i + o) / 1000)
    monkeypatch.setattr(claude_first, "ask", lambda *args, **kwargs: None)
    monkeypatch.setattr(provider_status, "clear", lambda *args: None)
    monkeypatch.setattr(free_llm, "paid_fallback_allowed", lambda: True)
    monkeypatch.setattr(free_llm, "_paid_cap", lambda *_: 10)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda *_: 0)
    monkeypatch.setattr(free_llm, "_most", lambda *_: 0.5)
    monkeypatch.setattr(free_llm, "_hold", lambda *_: "held")
    monkeypatch.setattr(free_llm, "_wait", lambda *_: None)
    monkeypatch.setattr(free_llm, "_tier_behind_ready", lambda: False)
    monkeypatch.setattr(free_llm, "_announced", set())
    monkeypatch.setattr(config, "GEMINI_API_KEY", "mock-paid")
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "mock-free")
    monkeypatch.setattr(config, "is_configured", lambda *_: True)

    def book(*args, **kwargs):
        used = gemini.used()
        billed.append((used.tokens_in + used.tokens_out + used.unanswered_in + used.unanswered_out) / 1000)

    def fake(system, prompt, schema, **kwargs):
        attempts.append(now[0])
        if variant == "estimated" and len(attempts) == 1:
            gemini._add_usage(gemini.Used(unanswered_in=100, unanswered_out=25))
            raise gemini.RequestTimedOut("no response")
        gemini._set_usage(100, 25)
        if variant not in ("answered", "stale") and len(attempts) == 1:
            if variant == "cancel":
                stop.set()
            elif variant == "monday":
                now[0] += timedelta(days=1)
            raise gemini.EmptyReply("billed without an answer")
        return dry.models.write(system, prompt, schema)

    def paid_only(model, system, prompt, schema, role, attempts, task_class, timeout, thinking):
        if variant == "stale":
            gemini._set_usage(500, 200)
            free_llm._attempts.get().append({"key": "free", "status": "skipped", "seconds": 0.0})
        return free_llm._paid_fallback(system, prompt, schema, model, task_class, "offline", outage=True)

    monkeypatch.setattr(free_llm.cost_ledger, "book", book)
    monkeypatch.setattr(gemini, "structured", fake)
    monkeypatch.setattr(free_llm, "_structured_on", paid_only)
    monkeypatch.setattr(script_engine, "_structured", lambda s, p, schema, **kw: _structured_writer(s, p, schema))
    expected = {"cancel": operator_jobs.JobCancelled, "monday": operator_jobs.Refusal}.get(variant)
    with pytest.raises(expected) if expected else nullcontext():
        with operator_jobs.cancellable(stop), ops.on_llm_call(lambda *a: logical.append(a)):
            trial.job(dry, lambda: now[0])
    total = 1 if expected else 2
    assert len(attempts) == total
    assert billed == [0.125] * total
    assert feed_budget.spent(dry, SUNDAY) == pytest.approx(7.80 + sum(billed))
    assert trial.spent_by(dry) == pytest.approx(sum(billed))
    assert len(logical) == (2 if variant in ("answered", "stale") else 1)
    assert not dry.get_setting(feed_budget.PENDING_TEST) and _rows(dry) == 0


@pytest.mark.parametrize("reason", [operator_jobs.JobCancelled, feed_budget.WeekChanged])
def test_a_stream_checks_the_permission_on_its_own_thread(monkeypatch, reason):
    from types import SimpleNamespace
    from src import claude_first

    caller = threading.get_ident()
    released, charged = [], []

    def permission():
        if threading.get_ident() != caller:
            raise reason()

    def stream(**kw):
        pytest.fail("the stream started after permission ended")

    monkeypatch.setattr(claude_first, "on", lambda: True)
    monkeypatch.setattr(claude_first, "hold", lambda amount: "held")
    monkeypatch.setattr(claude_first, "release", released.append)
    monkeypatch.setattr(claude_first, "settle", lambda *args: charged.append(args))
    endpoint = SimpleNamespace(stream=stream)
    send = llm._metered(lambda model: llm._streamed(endpoint, 3, model=model), "s", "p", 32)
    with ft.heard_between(permission), pytest.raises(reason):
        send("fake")
    assert released == ["held"] and not charged


@pytest.mark.parametrize("reserve", [True, False])
@pytest.mark.parametrize("path", ["iterations", "ordinary", "malformed", "timeout", "no_usage"])
def test_test_drafts_count_every_claude_cost_in_the_ledger(dry, monkeypatch, path, reserve):
    from types import SimpleNamespace as Box
    from src import claude_first, provider_status

    model = "claude-opus-5-5"
    start = {"iterations": 7.80, "ordinary": 7.89, "malformed": 7.88, "timeout": 7.99, "no_usage": 7.99}[path]
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": feed_budget.week_of(SUNDAY), "usd": start}))
    monkeypatch.setattr(trial, "MOST", 2)
    monkeypatch.setattr(claude_first, "on", lambda: reserve)
    monkeypatch.setattr(claude_first, "hold", lambda _: "offline")
    monkeypatch.setattr(claude_first, "release", lambda _: None)
    monkeypatch.setattr(claude_first, "_db", lambda: dry)
    monkeypatch.setattr(llm, "model_chain", lambda _: [model])
    monkeypatch.setattr(llm, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(provider_status, "clear", lambda *_: None)
    calls, ledger, logical = [], [], []

    def record(model, input_tokens, output_tokens, web_searches, cost_usd, task):
        ledger.append(cost_usd)
    monkeypatch.setattr(dry, "record_llm_usage", record)
    monkeypatch.setattr(llm, "_record_usage", record)

    def transport(**kwargs):
        calls.append(kwargs["model"])
        if len(calls) == 1:
            if path == "malformed":
                raise ValueError("malformed answer")
            if path == "timeout":
                raise llm.anthropic.APITimeoutError(request=Box())
        parts = [Box(model=model, input_tokens=20_000, output_tokens=0),
                 Box(model="claude-opus-4-8", input_tokens=20_000, output_tokens=1_000)] if path == "iterations" else []
        usage = Box(input_tokens=20_000, output_tokens=1_000, iterations=parts) if path != "no_usage" else None
        value = dry.models.write("system", kwargs["messages"][0]["content"], ft.TextPostDraft)
        return Box(usage=usage, model=model, stop_reason="end_turn", parsed_output=value)
    monkeypatch.setattr(llm, "_client", lambda: Box(beta=Box(messages=Box(parse=transport))))
    monkeypatch.setattr(script_engine, "_structured", llm.structured_call)

    if path == "no_usage" and not reserve:
        with pytest.raises(operator_jobs.Refusal):
            trial.job(dry, SUNDAY)
        assert len(calls) == 1 and dry.get_setting(feed_budget.PENDING_TEST)
        return
    with ops.on_llm_call(lambda *args: logical.append(args)):
        trial.job(dry, SUNDAY)
    if path == "iterations":
        assert ledger == [pytest.approx(0.205)]
        assert logical == [(model, 20_000, 1000)]
    if path == "ordinary":
        assert ledger == [pytest.approx(0.10)] * 2
    assert ledger and all(usd > 0 for usd in ledger)
    assert len(ledger) == len(calls) == (2 if path in ("malformed", "ordinary") or (path == "timeout" and not reserve)
                                        else 1)
    assert trial.spent_by(dry) == pytest.approx(round(sum(ledger), 4), abs=0.0001)
    assert feed_budget.spent(dry, SUNDAY) == pytest.approx(round(start + sum(ledger), 4), abs=0.0001)
    assert _rows(dry) == 0 and not dry.get_setting(feed_budget.PENDING_TEST)


@pytest.mark.parametrize("mode", ["timeout", "cancel", "monday", "success"])
def test_last_tier_checks_after_client_setup_and_counts_an_unanswered_request(dry, monkeypatch, mode):
    from types import SimpleNamespace as Box
    import openai
    from src import openai_llm, provider_status

    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astra")
    monkeypatch.setattr(trial, "MOST", 2)
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": feed_budget.week_of(SUNDAY), "usd": 7.99}))
    calls, ledger, stop, now = [], [], threading.Event(), [SUNDAY]
    monkeypatch.setattr(openai_llm, "_db", lambda: dry)
    monkeypatch.setattr(dry, "record_llm_usage", lambda *a, **k: ledger.append(a[4]))
    monkeypatch.setattr(provider_status, "clear", lambda *_: None)

    def create(**kwargs):
        calls.append(now[0])
        if mode == "timeout":
            raise openai.APITimeoutError(request=Box())
        return Box(usage=Box(input_tokens=4000, output_tokens=500))

    def build():
        if mode == "cancel":
            stop.set()
        if mode == "monday":
            now[0] += timedelta(days=1)
        return Box(responses=Box(create=create))

    def ask(s, p, schema, **kw):
        monkeypatch.setattr(openai_llm, "_answer", lambda *_: dry.models.write(s, p, schema))
        return openai_llm.structured("s", "p" * 6000, schema)
    monkeypatch.setattr(openai_llm, "_client", build)
    monkeypatch.setattr(script_engine, "_structured", ask)
    if mode in ("cancel", "monday"):
        exc = operator_jobs.JobCancelled if mode == "cancel" else operator_jobs.Refusal
        with pytest.raises(exc), operator_jobs.cancellable(stop):
            trial.job(dry, lambda: now[0])
        assert not calls and not ledger
    else:
        trial.job(dry, SUNDAY)
        assert len(calls) == len(ledger) == 1 and ledger[0] > 0.01
    assert trial.spent_by(dry) == pytest.approx(round(sum(ledger), 4))
    assert feed_budget.spent(dry, SUNDAY) == pytest.approx(round(7.99 + sum(ledger), 4))
    assert _rows(dry) == 0


@pytest.mark.parametrize("provider", ["gemini", "claude", "openai"])
@pytest.mark.parametrize("counts", [None, {}, {"input_tokens": 100}, {"output_tokens": 100},
                                    {"input_tokens": 0, "output_tokens": 0},
                                    {"input_tokens": "bad", "output_tokens": 1},
                                    {"input_tokens": -10, "output_tokens": 200},
                                    {"input_tokens": True, "output_tokens": 10},
                                    {"input_tokens": 20_000, "output_tokens": 1_000}])
def test_billed_answer_without_reliable_usage_blocks_the_next_draft(dry, monkeypatch, provider, counts):
    from types import SimpleNamespace as Box
    from src import claude_first, gemini, openai_llm, provider_status

    monkeypatch.setattr(trial, "MOST", 2)
    monkeypatch.setattr(provider_status, "clear", lambda *_: None)
    dry.set_setting(feed_budget.SPENT, json.dumps({"week": feed_budget.week_of(SUNDAY), "usd": 7.99}))
    calls = []
    usage = Box(**counts) if counts is not None else None

    if provider == "gemini":
        model = "gemini-3.8-flash"
        monkeypatch.setattr(config, "GEMINI_API_KEY", "offline")
        monkeypatch.setattr(gemini, "is_configured", lambda *_: True)
        monkeypatch.setattr(free_llm, "_hold", lambda *_: "held")
        monkeypatch.setattr(free_llm.cost_ledger, "book", lambda *a, **kw: None)

        def post(url, **kwargs):
            calls.append(provider)
            prompt = kwargs["json"]["input"]
            text = dry.models.write("system", prompt, ft.TextPostDraft).model_dump_json()
            answer = {"status": "completed",
                      "steps": [{"type": "model_output", "content": [{"type": "text", "text": text}]}]}
            if counts is not None:
                answer["usage"] = {"total_" + k: v for k, v in counts.items()}
            return Box(status_code=200, ok=True, json=lambda: answer)
        monkeypatch.setattr(gemini.requests, "post", post)

        def ask(s, p, schema, **kw):
            token = free_llm._attempts.set([])
            try:
                return free_llm._ask_billed(s, p, schema, model, "light")
            finally:
                free_llm._attempts.reset(token)
    elif provider == "claude":
        model = "claude-opus-5-5"
        monkeypatch.setattr(claude_first, "on", lambda: False)
        monkeypatch.setattr(llm, "model_chain", lambda _: [model])
        monkeypatch.setattr(llm, "_record_usage", lambda **kwargs: None)
        monkeypatch.setattr(llm, "RETRY_PAUSE_SECONDS", 0)

        def transport(**kwargs):
            calls.append(provider)
            value = dry.models.write("system", kwargs["messages"][0]["content"], ft.TextPostDraft)
            return Box(usage=usage, model=model, stop_reason="end_turn", parsed_output=value)
        monkeypatch.setattr(llm, "_client", lambda: Box(beta=Box(messages=Box(parse=transport))))
        ask = llm.structured_call
    else:
        monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astra")
        monkeypatch.setattr(openai_llm, "_db", lambda: dry)

        def create(**kwargs):
            calls.append(provider)
            return Box(usage=usage)
        monkeypatch.setattr(openai_llm, "_client", lambda: Box(responses=Box(create=create)))

        def ask(s, p, schema, **kw):
            monkeypatch.setattr(openai_llm, "_answer", lambda *_: dry.models.write(s, p, schema))
            return openai_llm.structured(s, p, schema)
    monkeypatch.setattr(script_engine, "_structured", ask)
    if counts and counts.get("input_tokens") == 20_000:
        trial.job(dry, SUNDAY)
        assert feed_budget.spent(dry, SUNDAY) >= 8.0 and trial.spent_by(dry) > 0
        assert not dry.get_setting(feed_budget.PENDING_TEST)
    else:
        with pytest.raises(operator_jobs.Refusal, match="cost"):
            trial.job(dry, SUNDAY)
        assert dry.get_setting(feed_budget.PENDING_TEST)
        with pytest.raises(operator_jobs.Refusal, match="cost"):
            trial.job(dry, SUNDAY)
    assert calls == [provider] and not _rows(dry)


def test_announce_never_displays_the_prior_jobs_spend(dry, monkeypatch):
    from types import SimpleNamespace as Box
    each = _paid(monkeypatch)
    jobs = operator_jobs.Jobs(dry)
    announced, completed = [], []
    for _ in range(2):
        jobs.submit(Box(submit=lambda run: run()), "Writing test drafts", lambda: trial.job(dry, SUNDAY),
                    lambda job, result: completed.append(job["state"]), resource=trial.RESOURCE,
                    announce=lambda job: announced.append(jobs.stakes(job["id"])["spent"]))
        assert trial.spent_by(dry) == pytest.approx(3 * each)
    assert completed == ["completed", "completed"]
    assert announced == [0, 0]


@pytest.mark.parametrize("path", ["query_list", "query_count", "query_arguments", "vision", "blocked"])
def test_a_failure_reading_answered_usage_never_clears_a_trial_charge(dry, monkeypatch, path):
    from types import SimpleNamespace as Box
    from src import gemini
    from src.feed_budget import CostUncertain

    monkeypatch.setattr(gemini, "is_configured", lambda *_: True)
    usage = {"total_input_tokens": 20_000, "total_output_tokens": 1000}
    data = {"status": "completed", "usage": usage, "steps": []}
    if path == "query_list":
        usage["grounding_tool_count"] = 1
    if path == "query_count":
        usage["grounding_tool_count"] = [{"type": "google_search", "count": "bad"}]
    if path == "query_arguments":
        data["steps"] = [{"type": "google_search_call", "arguments": "?"}]
    if path == "vision":
        data = {"usageMetadata": {"promptTokenCount": 20000, "candidatesTokenCount": 1000},
                "candidates": [{"finishReason": "STOP", "groundingMetadata": {"webSearchQueries": 5}}]}
    if path == "blocked":
        data = {"promptFeedback": {"blockReason": "SAFETY"}}
    calls = []

    def send(*args, **kwargs):
        calls.append(path)
        return Box(status_code=200, ok=True, json=lambda: data)

    monkeypatch.setattr(gemini.requests, "post", send)

    def run():
        with feed_budget.metered(dry, SUNDAY, trial=True) as check:
            for _ in range(2):
                check()
                try:
                    prompt = [{"type": "text", "text": "one"}] if path in ("vision", "blocked") else "one"
                    gemini.structured("system", prompt, ft.TextPostDraft, key="offline")
                except (gemini.GeminiError, TypeError, ValueError, AttributeError):
                    pass
    if path == "blocked":
        run()
        assert calls == [path, path] and not dry.get_setting(feed_budget.PENDING_TEST)
    else:
        with pytest.raises(CostUncertain):
            run()
        assert calls == [path] and dry.get_setting(feed_budget.PENDING_TEST)
