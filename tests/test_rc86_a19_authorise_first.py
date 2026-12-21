"""rc86 bot fixes 1, A19: the operator is checked before anything is answered or written.

Four orderings the audit's update fuzz found: a cover button (cov:, covlock:) tapped by someone else was answered
"Working" and given a job row before it was refused; a button with no data was written to the audit log as allowed
and answered "Unknown command /"; "/pause@some_other_bot" was run; and a stranger's plain text, photo or sticker
left no audit row at all. The taps and messages come through the bot's own poll loop."""
import time

import pytest

from tests.test_ui01d_operator_messages_leave import make_bot


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _rig(db, monkeypatch, name="this_bot"):
    bot, fake, dash = make_bot(db, monkeypatch)
    updates, answers, handled, me = [], [], [], {"username": name}
    bot.test_me = me
    wire = bot._api

    def api(method, **kw):
        if method == "getUpdates":
            return list(updates)
        if method == "getMe":
            return {"id": 123, "is_bot": True, **me}
        return wire(method, **kw)
    monkeypatch.setattr(bot, "_api", api)
    monkeypatch.setattr(bot, "_dispatch_tap", lambda cq, settled, work: work() and False)
    monkeypatch.setattr(bot, "_answer_callback", lambda qid, text="", **kw: answers.append(text))
    ids = iter(range(1, 1000))

    def handler(action, args):
        handled.append((action, args))
        return f"<b>{action}</b>"

    def send(update):
        updates[:] = [{"update_id": next(ids), **update}]
        bot.poll_once(handler, review_wait=True)
        bot.drain()
        updates.clear()

    def tap(data, sender=7, mid=None):
        cq = {"id": "q", "from": {"id": sender, "username": "someone"},
              "message": {"message_id": mid or dash, "chat": {"id": 100}, "date": int(time.time()), "text": "x"}}
        if data is not None:
            cq["data"] = data
        send({"callback_query": cq})

    def say(sender=7, **content):
        send({"message": {"message_id": 7000 + next(ids), "chat": {"id": 100 if sender == 7 else sender},
                          "from": {"id": sender, "username": "someone"}, "date": int(time.time()), **content}})
    return bot, fake, dash, tap, say, answers, handled


def _rows(db):
    return [(r["action"], r["payload"], r["status"]) for r in reversed(db.list_audit_logs(limit=50))]


def _jobs(db):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'operator_job:%'").fetchone()[0]


@pytest.mark.parametrize("data", ["cov:46:a", "covlock:46:a"])
def test_a_cover_button_tapped_by_someone_else_is_refused_before_anything(db, monkeypatch, data):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    jobs, sent = _jobs(db), len(fake.calls)
    tap(data, sender=999)
    assert answers == ["Not authorized."]                             # base: "Working", then "Not authorized."
    assert _jobs(db) == jobs and handled == []                        # base: one operator_job row
    assert _rows(db) == [("callback_query", data, "denied")]
    assert len(fake.calls) == sent                                    # nothing drawn or sent for them


def test_the_operators_cover_button_still_runs(db, monkeypatch):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    tap("cov:46:a")
    assert answers[0] == "Working" and handled == [("cov", "46:a")]
    said = len(answers)
    tap("cov:46:a", sender=999)                                       # and the same tap by someone else: nothing
    assert answers[said:] == ["Not authorized."] and handled == [("cov", "46:a")]   # base: "Working" first


@pytest.mark.parametrize("data", [None, "", "  "])
def test_a_button_with_no_data_runs_nothing_and_is_not_written_as_allowed(db, monkeypatch, data):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    before = fake.messages[dash]["text"]
    tap(data)
    assert handled == [] and fake.messages[dash]["text"] == before    # base: the handler ran "", "Unknown command /"
    assert [r[2] for r in _rows(db)] == ["ignored"]                    # base: "allowed"
    assert answers == ["This button points to nothing that exists, so nothing was done. Send /start for the "
                       "current screen."]
    tap(data, sender=999)
    assert [r[2] for r in _rows(db)] == ["ignored", "denied"] and answers[-1] == "Not authorized."


def test_a_command_addressed_to_another_bot_is_ignored(db, monkeypatch):
    from src.control import is_paused
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    del bot.test_me["username"]                                       # Telegram did not say the bot's name (yet)
    say(text="/status@any_name")
    assert handled == [("status", "")]                                # run as before: never dropped on a guess
    bot.test_me["username"] = "This_Bot"
    handled.clear()
    db_rows = len(_rows(db))
    sent = len(fake.calls)
    say(text="/pause@some_other_bot")
    assert handled == [] and not is_paused(db)                        # base: ("pause", "") ran
    assert len(_rows(db)) == db_rows and len(fake.calls) == sent      # not this bot's: not answered, not deleted
    say(text="/pause@this_bot now")                                   # its own name, in any case: run as ever
    assert handled == [("pause", "now")]
    assert _rows(db)[-1] == ("command", "/pause@this_bot now", "allowed")


@pytest.mark.parametrize("content, kind", [({"text": "hello"}, "text"), ({"photo": [{"file_id": "p"}]}, "photo"),
                                           ({"sticker": {"file_id": "s"}}, "sticker"),
                                           ({"photo": [{"file_id": "p"}], "caption": "/issue hello"}, "photo")])
def test_a_strangers_message_leaves_one_denied_row_and_nothing_else(db, monkeypatch, content, kind):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    sent = len(fake.calls)
    say(sender=999, **content)
    assert _rows(db) == [("message", kind, "denied")]                 # base: no row
    assert handled == [] and len(fake.calls) == sent
    assert "hello" not in str(_rows(db))                              # what kind of message, never its words


def test_a_strangers_messages_cannot_flood_the_audit_log(db, monkeypatch):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    for _ in range(bot.STRANGER_ROWS + 25):
        say(sender=999, text="hello")
    assert len(_rows(db)) == bot.STRANGER_ROWS == 10                  # 10 rows in 10 minutes, whoever sends them
    bot._stranger_rows[0] -= bot.STRANGER_WINDOW                      # ten minutes later
    say(sender=998, sticker={"file_id": "s"})
    assert _rows(db)[-1] == ("message", "sticker (+25 earlier not written)", "denied")   # none lost silently
    say(sender=999, text="/pause")                                    # their commands: written as before
    assert _rows(db)[-1] == ("command", "/pause", "denied") and handled == []
