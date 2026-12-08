"""U-09 (rc-cancelconfirm): Cancel job asks first only for a long or paid job (the operator's rule: confirm a long or
paid Cancel job; a short free one cancels at once), the confirmation says what is lost and offers Keep running and
Yes, cancel, a stale or replayed confirm cancels nothing and says so, and Cancel job is never the first button."""
import json
import threading
import time
from datetime import UTC, datetime, timedelta

from src import telegram_bot
from src.telegram_bot import TelegramApprovalBot
from src.telegram_ui import HOME, SCREENS, long_labels


def _bot(db):
    calls = []
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    bot._api = lambda method, **kw: calls.append((method, kw.get("data") or {})) or {"message_id": 900}
    return bot, calls


def _start(bot, title="Researching topic ideas", resource=None):
    """A job held running until the returned event is set; its id once it is running."""
    release = threading.Event()
    key = bot.start_operator_job(title, lambda: release.wait(60) and None, resource=resource or f"test:{title}")
    deadline = time.monotonic() + 30   # generous: a loaded CI worker is slow
    while bot.jobs.active[key][0].get("state") != "running":   # running_at is set with it (base has only the state)
        assert time.monotonic() < deadline, "the job never started"
        time.sleep(0.01)
    return key, release


def _age(bot, key, seconds):
    job = bot.jobs.active[key][0]
    job["running_at"] = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
    return job


def _tap(bot, data, message_id=70):
    bot._process_update({"update_id": 1, "callback_query": {
        "id": "q1", "data": data, "from": {"id": 555}, "message": {"message_id": message_id, "chat": {"id": 555}}}},
        lambda a, t: "")


def _screen(calls):
    """The text and keyboard of the last screen drawn."""
    for _method, data in reversed(calls):
        if "reply_markup" in data and ("text" in data or "caption" in data):
            return data.get("text") or data.get("caption"), json.loads(data["reply_markup"])["inline_keyboard"]
    raise AssertionError("no screen was drawn")


def _labels(rows):
    return [b["text"] for row in rows for b in row]


def _finish(bot, release):
    release.set()
    bot.drain()


def test_a_long_job_asks_before_cancelling_and_says_what_is_lost(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 200)
    _tap(bot, f"jobcancel:{key}")
    text, rows = _screen(calls)
    assert "Cancel this job?" in text and "Researching topic ideas" in text and "Running ~3 min" in text
    assert "spend" not in text   # nothing was spent: no spend line
    assert bot.jobs.active[key][0]["state"] == "running"   # nothing cancelled yet
    assert _labels(rows)[:2] == ["Keep running", "⏹ Yes, cancel"]
    assert rows[0][1]["callback_data"] == f"jobok:{key}" and rows[0][0]["callback_data"] == f"jobkeep:{key}"
    assert sum(b == HOME for row in rows for b in row) == 1 and long_labels(rows) == []
    assert any(b["callback_data"] == "jobs:" for row in rows for b in row)   # ← Jobs
    _finish(bot, release)


def test_a_paid_job_asks_even_when_short(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    db.record_llm_usage("gemini-3.8-flash", 1000, 500, 0, 0.04, task="test")
    _tap(bot, f"jobcancel:{key}")
    text, _rows = _screen(calls)
    assert "Cancel this job?" in text and "under a minute" in text
    assert "Spend recorded since it started: $0.04 (may include other work running at the same time)" in text
    assert "refunded" not in text   # the figure is not this job's alone, so it is not claimed as lost
    assert bot.jobs.active[key][0]["state"] == "running"
    _finish(bot, release)


def test_another_runs_spend_does_not_make_a_job_paid_but_its_own_runs_does(db):
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_mine", topic)
    db.create_run("run_other", topic)
    bot, _calls = _bot(db)
    # a render's spend, made by other work, is never a job's
    key, release = _start(bot)
    db.record_llm_usage("gemini-3.8-flash", 1000, 500, 0, 0.04, task="test", run_id="run_other")
    assert bot.job_tap("jobcancel", key, 70) == {"cancelled": True}
    _finish(bot, release)
    # a Carousel preview's scene plan is booked to the run its resource names: that is the job's spend
    for prefix in ("ccar", "rvx"):
        key, release = _start(bot, "Carousel preview", resource=f"{prefix}:{db.run_key('run_mine')}:2")
        db.record_llm_usage("gemini-3.8-flash", 1000, 500, 0, 0.30, task="test", run_id="run_other")
        assert bot.jobs.stakes(key)["spent"] == 0.0
        db.record_llm_usage("gemini-3.8-flash", 1000, 500, 0, 0.30, task="test", run_id="run_mine")
        tap = bot.job_tap("jobcancel", key, 70)
        assert "ask" in tap and abs(tap["ask"]["spent"] - 0.30) < 1e-9
        _finish(bot, release)
        db.record_llm_usage("x", 0, 0, 0, -0.30, task="test", run_id="run_mine")   # (never counted: cost > 0 only)


def test_a_sub_cent_spend_reads_under_a_cent(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    db.record_media_usage("provider", "item", 0.003)
    _tap(bot, f"jobcancel:{key}")
    text, _rows = _screen(calls)
    assert "Spend recorded since it started: under $0.01" in text and "$0.00" not in text
    _finish(bot, release)


def test_a_short_free_job_cancels_at_once(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    db.record_llm_usage("free-model", 1000, 500, 0, 0.0, task="test")   # a free call is no spend
    _tap(bot, f"jobcancel:{key}")
    text, rows = _screen(calls)
    assert "Cancellation requested" in text and "Cancel this job?" not in text
    assert bot.jobs.active[key][0]["state"] == "cancelling"
    _finish(bot, release)
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "cancelled"


def test_yes_cancel_cancels(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    _tap(bot, f"jobcancel:{key}")
    _tap(bot, f"jobok:{key}")
    text, _rows = _screen(calls)
    assert "Cancellation requested" in text and bot.jobs.active[key][0]["state"] == "cancelling"
    _finish(bot, release)
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "cancelled"


def test_keep_running_leaves_the_job_and_closes_the_question(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    _tap(bot, f"jobcancel:{key}")
    _tap(bot, f"jobkeep:{key}")
    text, _rows = _screen(calls)
    assert "Still running: Researching topic ideas" in text and bot.jobs.active[key][0]["state"] == "running"
    _tap(bot, f"jobok:{key}")   # the confirm replayed after Keep running
    text, _rows = _screen(calls)
    assert "That question has closed; nothing was cancelled" in text
    assert bot.jobs.active[key][0]["state"] == "running"
    _finish(bot, release)
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "completed"


def test_a_stale_confirm_is_harmless_and_says_so(db, monkeypatch):
    bot, calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    # used once: a second confirm, after the first cancelled, asks nothing more of the job
    _tap(bot, f"jobcancel:{key}")
    assert bot.job_tap("jobok", key, 71) == {"closed": True}   # another message's keyboard
    _tap(bot, f"jobcancel:{key}")
    clock = time.time()
    monkeypatch.setattr(telegram_bot.time, "time", lambda: clock + telegram_bot.STOP_CONFIRM_SECONDS + 1)
    assert bot.job_tap("jobok", key, 70) == {"closed": True}   # past its 5 minutes
    monkeypatch.undo()
    assert bot.jobs.active[key][0]["state"] == "running"
    # asked, then the job finished before the confirm: nothing cancelled, and it says the job had finished
    _tap(bot, f"jobcancel:{key}")
    _finish(bot, release)
    _tap(bot, f"jobok:{key}")
    text, _rows = _screen(calls)
    assert "That job has already finished; nothing was cancelled" in text
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "completed"
    # a replayed confirm or Cancel job on the finished job: the same, never an error
    _tap(bot, f"jobok:{key}")
    assert "That job has already finished; nothing was cancelled" in _screen(calls)[0]
    _tap(bot, f"jobcancel:{key}")
    assert "That job has already finished; nothing was cancelled" in _screen(calls)[0]
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "completed"


def test_cancel_job_is_never_the_first_button(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    card = next(json.loads(d["reply_markup"])["inline_keyboard"] for m, d in calls
                if "reply_markup" in d and f"jobcancel:{key}" in d["reply_markup"])
    assert card[0] == [{"text": "Jobs", "callback_data": "jobs:"}]
    assert card[1] == [{"text": "⏹ Cancel job", "callback_data": f"jobcancel:{key}"}]
    assert card[-1] == [HOME] and long_labels(card) == []
    _text, rows = bot.jobs_view()   # a second tap on Jobs lands on Refresh, never on a Cancel
    assert rows[0] == [{"text": "🔄 Refresh", "callback_data": "jobs:"}]
    assert rows[1][0]["callback_data"] == f"jobcancel:{key}"
    _finish(bot, release)


def test_the_job_taps_are_registered_screens_that_never_replay():
    from src.telegram_ui import replayable
    for prefix in ("jobcancel", "jobok", "jobkeep"):
        assert SCREENS[prefix][2] == "jobs:" and not replayable(f"{prefix}:abc")
    assert telegram_bot.TelegramApprovalBot._stale_tap("jobok:abc")   # not replayed after an outage


def test_the_poll_loop_decides_at_once_and_draws_the_question(db, monkeypatch):
    """The live path: a tap is decided in the poll loop (never waiting for a free slot), then its screen is drawn."""
    from src.telegram_state import initialize
    bot, calls = _bot(db)
    initialize(db)
    updates = []
    api = bot._api
    bot._api = lambda method, **kw: list(updates) if method == "getUpdates" else api(method, **kw)
    bot._offset = 0
    key, release = _start(bot)
    _age(bot, key, 120)

    def tap(data, update_id):
        updates[:] = [{"update_id": update_id, "callback_query": {
            "id": f"q{update_id}", "data": data, "from": {"id": 555},
            "message": {"message_id": 70, "chat": {"id": 555}, "text": "x"}}}]
        bot.poll_once(lambda a, t: "")
        updates.clear()

    tap(f"jobcancel:{key}", 1)
    assert bot.jobs.active[key][0]["state"] == "running"
    deadline = time.monotonic() + 30   # generous: a loaded CI worker is slow
    while not any("Cancel this job?" in str(d.get("text")) for _m, d in calls):
        assert time.monotonic() < deadline, "the question was never drawn"
        time.sleep(0.02)
    tap(f"jobok:{key}", 2)
    assert bot.jobs.active[key][0]["state"] == "cancelling"   # decided in the loop, before the screen
    _finish(bot, release)   # the Jobs screen and the job's own "cancelled" ending both draw, in either order
    assert any("Cancellation requested" in str(d.get("text")) for _m, d in calls)
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "cancelled"


def test_the_question_follows_its_panel_when_a_redraw_moves_it(db):
    bot, _calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    assert "ask" in bot.job_tap("jobcancel", key, 70)
    bot._panel_aliases[70] = 88   # the panel was redrawn as message 88
    assert bot.job_tap("jobok", key, 88) == {"cancelled": True}
    _finish(bot, release)


def test_a_double_tapped_yes_or_an_old_cancel_says_already_requested(db):
    bot, calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    _tap(bot, f"jobcancel:{key}")
    _tap(bot, f"jobok:{key}")
    assert "Cancellation requested" in _screen(calls)[0]
    for data in (f"jobok:{key}", f"jobcancel:{key}", f"jobkeep:{key}"):   # the double tap; older keyboards
        _tap(bot, data)
        text, rows = _screen(calls)
        assert "⏹ Cancellation already requested" in text, data
        assert "nothing was cancelled" not in text and "Cancel this job?" not in text and "Still running" not in text
        assert "Researching topic ideas · cancelling" in text   # listed as stopping, with no second Cancel
        assert not any(b["callback_data"].startswith("jobcancel:") for row in rows for b in row)
    _finish(bot, release)
    assert json.loads(db.get_setting(f"operator_job:{key}"))["state"] == "cancelled"


def test_after_a_restart_an_interrupted_job_is_called_interrupted(db, monkeypatch):
    from src import process_state
    bot, _calls = _bot(db)
    key, release = _start(bot)
    _age(bot, key, 120)
    _tap(bot, f"jobcancel:{key}")   # asked; the question is kept across the restart
    after, calls = _bot(db)          # the restarted bot: the job is not this process's
    monkeypatch.setattr(process_state, "identity", lambda pid: None)   # the old process is gone
    _tap(after, f"jobkeep:{key}")
    text = _screen(calls)[0]
    assert "That job was interrupted: the bot process running it stopped." in text and "finished" not in text
    _tap(after, f"jobcancel:{key}")
    _tap(after, f"jobok:{key}")
    text = _screen(calls)[0]
    assert "That job was interrupted: the bot process running it stopped; nothing was cancelled." in text
    monkeypatch.undo()
    _finish(bot, release)
