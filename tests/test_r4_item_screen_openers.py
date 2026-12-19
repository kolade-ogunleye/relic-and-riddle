"""An item's button that only opens a screen leaves its item open (r4 integration review, 2026-12-19).

"🔎 Check YouTube Short" (shfind) is not replayable: ← must not run its look-up again (telegram_ui.NOT_REPLAYABLE). The
notifications panel read "not replayable" as "an action", ran it as one (_act_on_item), and an action that raised no
error is done: the "YouTube Short unconfirmed" item closed as handled the moment its check screen opened, before the
operator said anything. Its outcome is recorded by ✅ It's on YouTube (shlive) or 📤 Not there, post it (shnot), which
resolve the item (main.PipelineCoordinator._short_settled). The same holds for every not-replayable screen that only
opens a question or a flow: telegram_ui.OPENS_ONLY."""
import pytest
import test_ui01a_notifications_panel as ui01a

from src import config, notifications, telegram_ui


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _short_item(db, bot):
    notifications.say(bot.notify, "⚠️ <b>YouTube Short unconfirmed</b>\n<b>Petra</b>\nCheck YouTube Short when you "
                      "know where it is.", group="needs", key="short:r1", run="r1", replace=True,
                      actions=[{"text": "🔎 Check YouTube Short", "callback_data": "shfind:k1"},
                               {"text": "🗓️ Posting", "callback_data": "cpost:k1"}])
    return next(i for i in notifications.open_items(db) if i["dedupe_key"] == "short:r1")


def test_checking_a_short_keeps_its_item_open_until_an_answer_is_recorded(db, monkeypatch):
    bot, _fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    item = _short_item(db, bot)
    opened = []

    def handler(action, args):
        opened.append(action)
        return ("▶️ <b>Check YouTube Short</b>\nUpload-Post's history has no upload of it.",
                [[{"text": "✅ It's on YouTube", "callback_data": "shlive:k1"}]])
    check = next(a for a in item["actions"] if a["callback_data"].startswith("shfind:"))
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(check)}", handler)
    assert opened == ["shfind"]                                          # the check screen was drawn
    assert notifications.get(db, item["id"])["state"] == notifications.OPEN   # nothing is answered yet
    notifications.resolve(db, "short:r1")                               # shlive/shnot settle it (_short_settled)
    assert notifications.get(db, item["id"])["state"] != notifications.OPEN


@pytest.mark.parametrize("callback", sorted(telegram_ui.OPENS_ONLY))
def test_a_screen_that_only_opens_is_never_run_as_an_items_action(callback):
    assert callback in telegram_ui.SCREENS and callback in telegram_ui.NOT_REPLAYABLE
    assert not telegram_ui.replayable(f"{callback}:x")                  # ← still never repeats it
    assert notifications.opens_a_screen(f"{callback}:x")               # the item stays open when it is tapped


@pytest.mark.parametrize("callback", ["shlive", "shnot", "shundo", "fbtgo", "fbpgo", "fbtok", "fbpno", "ttok", "ttno",
                                      "runstopok", "jobok", "unqueue"])
def test_an_action_that_records_an_answer_still_closes_its_item(callback):
    assert not notifications.opens_a_screen(f"{callback}:x")
