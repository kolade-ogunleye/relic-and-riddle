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
