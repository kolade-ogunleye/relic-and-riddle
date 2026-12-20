"""r5 review F5: the reply under a review card never repeats a slot line the card already states.

needs_publish_reply and the "📋 In full" reply looked for the slot line's whole form on the card. A card showing a
shorter form (telegram_bot.CLOSE_FORMS: the close without "audience", in the operator's zone alone, compact) failed
that test, so the reply under it repeated the whole line, and a card whose list was whole on it sent a reply for that
line alone. Any form on the card now counts as the slot line shown (telegram_bot.slot_shown); the whole line goes in
the reply only when no form is on the card."""
import pytest

from src import config, telegram_bot
from src.telegram_bot import CLOSE_FORMS, TelegramApprovalBot, _schedule_line, needs_publish_reply
from tests import test_qf43_publishable_card as qf43
from tests.test_qf43_publishable_card import PAYLOAD, put, review_fingerprint

review = qf43.review   # QF-43's review fixture: its run and database

ZONES = {"TIMEZONE": "America/Edmonton", "POST_TIMEZONE": "America/New_York"}   # production's: the forms differ


@pytest.fixture(autouse=True)
def production_zones(monkeypatch):
    for name, zone in ZONES.items():
        monkeypatch.setattr(config, name, zone)
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)


def _posted():
    from src import publishable
    from tests.test_qf43_publishable_card import _TopicOnly
    posted = publishable.card_record(PAYLOAD, _TopicOnly())
    posted["closes"] = "2026-12-20T06:30:00+00:00"   # Sun 00:30 ABT (01:30 EST audience): each form differs
    return posted


@pytest.mark.parametrize("form", CLOSE_FORMS)
def test_any_form_on_the_card_is_the_slot_line_shown(form):
    posted = _posted()
    line = _schedule_line(posted, form)
    assert line and (form == "whole" or line != _schedule_line(posted))
    card = "🎬 <b>Master review</b>\n\n📌 <b>The City Inside the Hill</b>\n" + line + "Its body.\n"
    assert telegram_bot.slot_shown(card, posted)
    without = card.replace(line, "")
    assert not telegram_bot.slot_shown(without, posted)
    # The slot line is never the reason for a reply when a form of it is on the card
    assert needs_publish_reply(card, posted) == needs_publish_reply(card + _schedule_line(posted), posted)


@pytest.mark.parametrize("form", ["zones", "operator", "compact"])
def test_the_reply_under_a_card_with_a_short_slot_line_does_not_repeat_it(review, monkeypatch, form):
    db, _ = review
    payload = dict(PAYLOAD, narration_script="Word " * 900, caption="A sentence for the caption. " * 30,
                   qa_summary="QA findings\n" + "\n".join(f"· finding {n} " + "detail " * 12 for n in range(12)))
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    monkeypatch.setattr(telegram_bot, "CLOSE_FORMS", (form,))   # the card states the slot line in this form only
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    calls = []
    monkeypatch.setattr(bot, "_api",
                        lambda method, **kw: calls.append((method, kw.get("data", {}))) or {"message_id": 300})
    bot.send_review_card("run_stone", payload)
    card, *reply = [d["text"] for m, d in calls if m == "sendMessage"]
    assert reply, "the full card's list is in the reply"
    assert "🗓 <b>Slot:</b>" in card
    assert not any("🗓 <b>Slot:</b>" in text for text in reply), reply[0][:300]
