"""TG G5: Telegram intake, callbacks and expiring confirmations (QF-168, 220, 177, 178, 189, 190, 191, 192, 232).

Each test drives the real intake (`poll_once` with a fake Bot API: getUpdates hands the updates in, every other call
is recorded) and asserts what was persisted and every Telegram call made. Nothing calls Telegram."""
import json
import time

import pytest

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


class FakeTelegram:
    """The Bot API: getUpdates serves `inbox` batches; sends get ids; edits of unknown messages fail as Telegram's."""

    def __init__(self):
        self.next_id, self.calls, self.messages, self.deleted, self.inbox = 100, [], {}, set(), []

    def __call__(self, method, timeout=30, **kw):
        data = dict(kw.get("data") or {})
        self.calls.append((method, data))
        if method == "getUpdates":
            return self.inbox.pop(0) if self.inbox else []
        if method == "sendMessage":
            self.next_id += 1
            self.messages[self.next_id] = data
            return {"message_id": self.next_id}
        if method.startswith("editMessage"):
            mid = int(data["message_id"])
            if mid in self.deleted or mid not in self.messages:
                raise RuntimeError("Telegram editMessageText failed: HTTP 400 Bad Request: message to edit not found")
            self.messages[mid] = {**self.messages[mid], **data}
            return {"message_id": mid}
        if method == "deleteMessage":
            self.deleted.add(int(data["message_id"]))
        return True

    def answers(self):
        return [d.get("text") for m, d in self.calls if m == "answerCallbackQuery"]

    def keyboard(self, mid):
        markup = self.messages[mid].get("reply_markup")
        return json.loads(markup)["inline_keyboard"] if markup else []


def make_bot(db, monkeypatch, fake=None):
    from src import notice_conditions
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    fake = fake or FakeTelegram()
    monkeypatch.setattr(bot, "_api", fake)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    monkeypatch.setattr(bot, "_delete_soon", bot.delete_message)
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    monkeypatch.setattr(bot.layout, "start", lambda: None)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [])
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    return bot, fake


_ids = iter(range(1000, 100000))


def tap(data, mid, *, user=7, chat=100):
    n = next(_ids)
    return {"update_id": n, "callback_query": {"id": f"cq{n}", "data": data, "from": {"id": user, "first_name": "Op"},
                                               "message": {"message_id": mid, "chat": {"id": chat}}}}


def deliver(bot, fake, *updates):
    fake.inbox.append(list(updates))
    bot.poll_once(timeout=0)


def a_run(db, run_id="pr1", status="producing"):
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    db.update_run(run_id, status, script_payload={"title": f"Title {run_id}", "topic_id": topic})
    return run_id


# ------------------------------------------------------------------------------------------------ QF-168

def _cancels(db, monkeypatch):
    calls = []
    real = db.request_run_cancel
    monkeypatch.setattr(db, "request_run_cancel", lambda run_id: calls.append(run_id) or real(run_id))
    return calls


def test_qf168_confirm_after_keep_cancels_nothing(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    calls = _cancels(db, monkeypatch)
    mid = bot.send_progress_card(run, "Petra")
    key = db.run_key(run)
    deliver(bot, fake, tap(f"pstop:{key}", mid))
    assert [b["callback_data"] for b in fake.keyboard(mid)[0]] == [f"pkeep:{key}", f"pstopok:{key}"]
    deliver(bot, fake, tap(f"pkeep:{key}", mid))
    deliver(bot, fake, tap(f"pstopok:{key}", mid))     # the old confirm button, tapped after Keep
    assert calls == [] and db.get_setting("cancel_run:" + run) is None
    assert fake.answers()[-1].startswith("That question has closed; nothing was cancelled")
    assert fake.keyboard(mid) == [[{"text": "Cancel run", "callback_data": f"pstop:{key}"}]]


def test_qf168_confirm_after_expiry_cancels_nothing(db, monkeypatch):
    from src import telegram_bot as tb
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    calls = _cancels(db, monkeypatch)
    mid = bot.send_progress_card(run, "Petra")
    key = db.run_key(run)
    deliver(bot, fake, tap(f"pstop:{key}", mid))
    later = time.time() + tb.STOP_CONFIRM_SECONDS + 1
    monkeypatch.setattr(tb.time, "time", lambda: later)
    assert bot._progress_buttons(run) == [[{"text": "Cancel run", "callback_data": f"pstop:{key}"}]]
    deliver(bot, fake, tap(f"pstopok:{key}", mid))
    assert calls == [] and db.get_setting("cancel_run:" + run) is None
    assert fake.answers()[-1].startswith("That question has closed")


def test_qf168_confirm_for_another_run_or_message_cancels_nothing(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    run_a, run_b = a_run(db, "pr_a"), a_run(db, "pr_b")
    calls = _cancels(db, monkeypatch)
    mid = bot.send_progress_card(run_a, "Petra")
    other = fake("sendMessage", data={"chat_id": "100", "text": "an unrelated card"})["message_id"]
    deliver(bot, fake, tap(f"pstop:{db.run_key(run_a)}", mid))
    deliver(bot, fake, tap(f"pstopok:{db.run_key(run_b)}", mid))   # the wrong run on this message
    deliver(bot, fake, tap(f"pstopok:{db.run_key(run_a)}", other))  # the right run from another message
    assert calls == []
    assert db.get_setting("cancel_run:" + run_a) is None and db.get_setting("cancel_run:" + run_b) is None


def test_qf168_confirmation_survives_another_process_redraw_and_sets_one_request(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    calls = _cancels(db, monkeypatch)
    mid = bot.send_progress_card(run, "Petra")
    key = db.run_key(run)
    deliver(bot, fake, tap(f"pstop:{key}", mid))
    worker, _ = make_bot(db, monkeypatch, fake)          # the render worker's own bot object redraws the panel
    assert [b["callback_data"] for b in worker._progress_buttons(run)[0]] == [f"pkeep:{key}", f"pstopok:{key}"]
    deliver(bot, fake, tap(f"pstopok:{key}", mid))
    deliver(bot, fake, tap(f"pstopok:{key}", mid))      # a second tap of the same button
    assert calls == [run] and db.get_setting("cancel_run:" + run) == "requested"
    assert fake.answers()[-2].startswith("Cancel requested")
    assert fake.answers()[-1].startswith("That question has closed")


# ------------------------------------------------------------------------------------------------ QF-220

def test_qf220_an_overlong_numeric_target_is_answered_before_any_lookup(db, monkeypatch):
    from src.telegram_bot import UNKNOWN_BUTTON
    bot, fake = make_bot(db, monkeypatch)
    a_run(db)
    lookups = []
    real = db.resolve_run
    monkeypatch.setattr(db, "resolve_run", lambda ref: lookups.append(ref) or real(ref))
    for data in ("rva:" + "9" * 24, "pstop:" + "9" * 19, "nopen:" + "9" * 30, "page:dash:" + "9" * 40, "rva:²"):
        fake.calls.clear()
        deliver(bot, fake, tap(data, 101))
        assert [m for m, _ in fake.calls] == ["getUpdates", "answerCallbackQuery"], data
        assert fake.answers() == [UNKNOWN_BUTTON]
    assert lookups == []
    assert db.resolve_run("9" * 24) == "9" * 24 and db.resolve_run("²") == "²"   # never handed to SQLite
    assert db.resolve_run("1") == "pr1"


def test_qf220_a_missing_reference_says_it_expired_and_how_to_recover(db, monkeypatch):
    from src.telegram_bot import EXPIRED_BUTTON
    bot, fake = make_bot(db, monkeypatch)
    deliver(bot, fake, tap("ref:" + "0" * 40, 101))
    assert [m for m, _ in fake.calls] == ["getUpdates", "answerCallbackQuery"]
    assert fake.answers() == [EXPIRED_BUTTON] and "/start" in EXPIRED_BUTTON


class _Resp:
    def __init__(self, status, body):
        self.status_code, self.ok, self._body = status, status < 400, body
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._body


def _wire(monkeypatch, statuses):
    """telegram_bot._post answering each answerCallbackQuery with the next status (the real _api runs)."""
    from src import telegram_bot as tb
    sent = []

    def post(url, timeout=30, **kw):
        method = url.rsplit("/", 1)[1]
        sent.append(method)
        if method == "answerCallbackQuery":
            status = statuses.pop(0) if statuses else 200
            return _Resp(status, {"ok": True, "result": True} if status == 200 else
                         {"ok": False, "description": "Service Unavailable"})
        return _Resp(200, {"ok": True, "result": {"message_id": 900}})
    monkeypatch.setattr(tb, "_post", post)
    monkeypatch.setattr(tb.time, "sleep", lambda s: None)
    return sent


def test_qf220_a_503_answer_is_retried_and_remembered_only_once_acknowledged(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    sent = _wire(monkeypatch, [503, 503])
    assert bot._answer_callback("q1", "Decision saved") is True
    assert sent == ["answerCallbackQuery"] * 3 and "q1" in bot._answered
    assert bot._answer_callback("q1", "again") is False and len(sent) == 3   # answered: never a second call


def test_qf220_an_answer_never_acknowledged_is_not_remembered_and_a_refusal_still_reaches_the_chat(db, monkeypatch):
    from src import telegram_bot as tb
    bot = tb.TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    sent = _wire(monkeypatch, [503] * 50)
    clock = iter(range(0, 1000))
    monkeypatch.setattr(tb.time, "monotonic", lambda: float(next(clock)))
    assert bot._answer_callback("q2", "Decision saved") is False
    assert "q2" not in bot._answered and 1 < sent.count("answerCallbackQuery") < 10
    notes = []
    monkeypatch.setattr(bot, "notify", lambda text, **kw: notes.append(text) or 1)
    bot._say_refusal({"id": "q2"}, "This review changed since this card was drawn, so nothing was done.")
    assert notes == ["This review changed since this card was drawn, so nothing was done."]


def test_qf220_a_permanent_refusal_is_not_retried(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    sent = _wire(monkeypatch, [400])
    assert bot._answer_callback("q3", "x") is False and sent == ["answerCallbackQuery"] and "q3" not in bot._answered


# ------------------------------------------------------------------------------------------------ QF-232

def test_qf232_packing_a_keyboard_twice_leaves_the_caller_intact_and_the_wire_identical(db):
    from src import telegram_state as ts
    ts.initialize(db)
    values = ["a" * 64, "b" * 65, "風" * 21, "風" * 22]
    payload = {"reply_markup": {"inline_keyboard": [[{"text": "t", "callback_data": v}] for v in values]}}
    original = json.loads(json.dumps(payload))
    first, second = ts.prepare(db, payload), ts.prepare(db, payload)
    assert payload == original and first == second

    def wire(p):
        return [b["callback_data"] for row in json.loads(p["reply_markup"])["inline_keyboard"] for b in row]
    assert all(len(d.encode("utf-8")) <= 64 for d in wire(first))
    assert [ts.decode(db, d) for d in wire(second)] == values


# ------------------------------------------------------------------------------------------------ QF-177

def _layout_settings(db):
    with db._conn() as conn:
        return dict(conn.execute("SELECT key, value FROM settings WHERE key LIKE 'layout-%'").fetchall())


def test_qf177_a_foreign_chat_moves_no_cursor_and_deletes_nothing_and_the_next_update_is_processed(db, monkeypatch):
    from src.layout_repost import NEWEST_KEY, SWEPT_UPTO_KEY, chat_scope, cursor_key
    from src.telegram_layout import put_slot
    bot, fake = make_bot(db, monkeypatch)
    put_slot(db, "dashboard", 40)
    scope = chat_scope(bot)
    assert scope == "123:100"
    db.set_setting(cursor_key(NEWEST_KEY, scope), "46")
    db.set_setting(cursor_key(SWEPT_UPTO_KEY, scope), "46")
    before = _layout_settings(db)
    deliver(bot, fake, tap("n:1", 9000, user=999, chat=999),
            {"update_id": next(_ids), "message": {"message_id": 9500, "chat": {"id": 999}, "from": {"id": 999},
                                                  "date": int(time.time()), "text": "hi"}})
    assert _layout_settings(db) == before
    assert getattr(bot, "_recent_ids", {}) == {}
    fake.calls.clear()
    assert bot.layout.repost.sweep(force=True) == 0
    assert not [m for m, _ in fake.calls if m.startswith("delete")]
    deliver(bot, fake, {"update_id": next(_ids), "message": {"message_id": 48, "chat": {"id": 100}, "from": {"id": 7},
                                                             "date": int(time.time()), "text": "hello"}})
    assert db.get_setting(cursor_key(NEWEST_KEY, scope)) == "48"
    fake.calls.clear()
    assert bot.layout.repost.sweep(force=True) == 2                    # 47 and 46 in this chat; 48 is being read
    deleted = [json.loads(d["message_ids"]) for m, d in fake.calls if m == "deleteMessages"]
    assert deleted == [[47, 46]]


# ------------------------------------------------------------------------------------------------ QF-178

def _inbox(db, update_id):
    from src import telegram_state as ts
    return ts.get(db, "inbox", f"123:{update_id}")


def test_qf178_a_failed_admission_keeps_the_offset_and_the_update_is_processed_next_poll(db, monkeypatch):
    import sqlite3

    from src import telegram_state as ts
    bot, fake = make_bot(db, monkeypatch)
    run = a_run(db)
    mid = bot.send_progress_card(run, "Petra")
    first, second = tap(f"pstop:{db.run_key(run)}", mid), tap(f"pkeep:{db.run_key(run)}", mid)
    real = ts.admit
    fails = iter([True])
    monkeypatch.setattr(ts, "admit", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError(
        "database is locked")) if next(fails, False) else real(*a, **k))
    fake.inbox += [[first, second], [first, second]]
    bot.poll_once(timeout=0)
    assert bot._offset in (None, first["update_id"])                 # not past the update that was not admitted
    assert _inbox(db, first["update_id"]) is None and _inbox(db, second["update_id"]) is None
    assert ts.get(db, "cancel-ask", run) is None and fake.answers() == []
    bot.poll_once(timeout=0)
    offsets = [d.get("offset") for m, d in fake.calls if m == "getUpdates"]
    assert offsets[1] in (None, first["update_id"]) and bot._offset == second["update_id"] + 1
    assert _inbox(db, first["update_id"])["state"] == "done" and _inbox(db, second["update_id"])["state"] == "done"
    assert fake.answers() == [fake.answers()[0], "Still making it"] and fake.answers()[0].startswith("Cancel this run?")


def test_qf178_at_saturation_every_tap_is_answered_and_none_is_left_pending(db, monkeypatch):
    from src import telegram_state as ts
    from src.telegram_bot import TelegramApprovalBot
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_queue_navigation", TelegramApprovalBot._queue_navigation.__get__(bot))
    run = a_run(db)
    mid = bot.send_progress_card(run, "Petra")
    for _ in range(16):
        assert bot._dispatch_slots.acquire(False)
    taps = [tap(f"pstop:{db.run_key(run)}", mid), tap("rva:1", 300), tap("n:1", 301), tap("cstat:", 302)]
    deliver(bot, fake, *taps)
    for _ in range(16):
        bot._dispatch_slots.release()
    assert fake.answers() == [TelegramApprovalBot.BUSY_TAP] * 4
    assert [_inbox(db, t["update_id"])["state"] for t in taps] == ["refused"] * 4
    assert ts.get(db, "cancel-ask", run) is None and db.get_setting("cancel_run:" + run) is None


def test_qf178_a_restart_says_taps_an_earlier_process_left_unfinished_and_never_replays_them(db, monkeypatch):
    import os

    from src import notifications as notes
    from src import telegram_state as ts
    bot, fake = make_bot(db, monkeypatch)
    ts.initialize(db)
    with db._conn() as conn:   # an approve admitted 20 minutes ago by a process that then stopped
        conn.execute("INSERT INTO telegram_transport VALUES ('inbox', '123:55', ?, ?)",
                     (json.dumps({"state": "admitted", "pid": os.getpid() + 1, "label": "approve"}),
                      time.time() - 1200))
        conn.execute("INSERT INTO telegram_transport VALUES ('inbox', '123:56', ?, ?)",
                     (json.dumps({"state": "done", "pid": os.getpid() + 1, "label": "approve"}), time.time() - 1200))
    deliver(bot, fake)
    assert _inbox(db, 55)["state"] == "interrupted" and _inbox(db, 56)["state"] == "done"
    item = [i for i in notes.open_items(db) if i["dedupe_key"] == "taps-interrupted"]
    assert len(item) == 1 and "Approve" in item[0]["body"] and "not run again" in item[0]["body"]
    deliver(bot, fake)                                                   # said once a process
    assert len([i for i in notes.open_items(db) if i["dedupe_key"] == "taps-interrupted"]) == 1


# ------------------------------------------------------------------------------------------------ QF-189

def test_qf189_the_outage_policy_holds_across_a_backlog_of_more_than_200_updates(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    db.set_setting(bot.LAST_POLL_KEY, str(time.time() - 3600))      # down for an hour
    dispatched = []
    monkeypatch.setattr(bot, "_process_update", lambda update, handler: dispatched.append(
        (update.get("callback_query") or {}).get("data")))
    old = [tap("qrender:01_topic" if i % 2 else "postnow:1", 101) for i in range(205)]
    fake.inbox += [old[:100], old[100:200], old[200:]]
    for _ in range(3):
        bot.poll_once(timeout=0)
    offline = "Made while the bot was offline: tap it again if you still want it"
    assert dispatched == [] and fake.answers() == [offline] * 205
    assert [d["callback_query_id"] for m, d in fake.calls if m == "answerCallbackQuery"][100] == old[100][
        "callback_query"]["id"]                                         # the 101st, a posting tap, refused too
    fresh = tap("postnow:1", 101)
    deliver(bot, fake, fresh)                                            # the backlog is drained: taps work again
    assert dispatched == ["postnow:1"]


def test_qf189_a_short_batch_ends_the_policy_and_an_admission_failure_keeps_it(db, monkeypatch):
    import sqlite3

    from src import telegram_state as ts
    bot, fake = make_bot(db, monkeypatch)
    db.set_setting(bot.LAST_POLL_KEY, str(time.time() - 3600))
    dispatched = []
    monkeypatch.setattr(bot, "_process_update", lambda update, handler: dispatched.append(
        (update.get("callback_query") or {}).get("data")))
    first, second = tap("postnow:1", 101), tap("postnow:2", 101)
    real, failures = ts.admit, [second["update_id"]]

    def admit(db_, bot_id, update_id, *a):
        if update_id in failures:   # the second update's first admission fails
            failures.remove(update_id)
            raise sqlite3.OperationalError("database is locked")
        return real(db_, bot_id, update_id, *a)
    monkeypatch.setattr(ts, "admit", admit)
    fake.inbox += [[first, second], [second]]                           # a short batch, cut by the failure
    bot.poll_once(timeout=0)
    bot.poll_once(timeout=0)                                             # the rest fetched again: still the outage
    assert dispatched == [] and len(fake.answers()) == 2
    deliver(bot, fake, tap("postnow:3", 101))
    assert dispatched == ["postnow:3"]


# ------------------------------------------------------------------------------------------------ QF-190

class _Reached(Exception):
    """The entry point went past its identity check (its coordinator would now talk to Telegram)."""


@pytest.mark.parametrize("command", [["bot"], ["daemon", "--time", "07:00"]])
@pytest.mark.parametrize("environment, token, allowed", [
    ("development", "8837268021:x", False), ("production", "8701645452:x", False),
    ("staging", "8701645452:x", False),
    ("development", "8701645452:x", True), ("production", "8837268021:x", True)])
def test_qf190_manual_entry_points_run_only_as_their_environments_bot(monkeypatch, capsys, command, environment,
                                                                         token, allowed):
    import main
    from src import telegram_bot as tb
    requests_made = []
    monkeypatch.setattr(tb, "_post", lambda url, **kw: requests_made.append(url))
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)

    def coordinator(**kw):
        raise _Reached()
    monkeypatch.setattr(main, "PipelineCoordinator", coordinator)
    monkeypatch.setattr(main, "PipelineDatabase", lambda *a, **k: None)
    if allowed:
        with pytest.raises(_Reached):
            main.main(command)
    else:
        assert main.main(command) == 2
        assert "Nothing was started" in capsys.readouterr().err
    assert requests_made == []


def test_qf190_no_token_is_not_an_identity_mismatch():
    from src.bot_identity import identity_problem
    assert identity_problem("", "development") is None and identity_problem("your_token", "production") is None
