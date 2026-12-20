"""A full review card keeps its "Also posted" count whatever the hour (r4 integration, CI 50516847280).

In production's operator zone (America/Edmonton, audience America/New_York) the review's close time gains the
audience's weekday ("Sat 19 Dec 23:30 ABT (Sun 00:30 EST audience)") when the close falls on another day there: an
hour a day. On a full card those four characters left no room for the "📤 Also posted: N items in the reply" line, so
a card's count came and went with the clock. The close takes the longest of its forms that leaves the count its room
(telegram_bot.CLOSE_FORMS: whole, both zones without "audience", the operator's zone alone); the last rung, "compact",
only keeps the slot line on a card too full for the others, never for the count (QF-43's order, r5 review F1)."""
from datetime import UTC, datetime, timedelta

import pytest

from src import config
from src.telegram_bot import CLOSE_FORMS, TelegramApprovalBot, _schedule_line, _tg_len, needs_publish_reply
from src.telegram_pages import PAGE_ABOVE
from tests.test_qf43_publishable_card import PAYLOAD, _TopicOnly


def _full_card(monkeypatch, now: datetime):
    from src import publishable
    payload = dict(PAYLOAD, caption="A sentence of ordinary length for the caption. " * 16 + "\n#StoneCity",
                   carousel_caption="Swipe through the rooms. " * 12, narration_script="Word " * 900,
                   qa_summary="QA findings\n" + "\n".join(f"· finding {n} " + "detail " * 12 for n in range(12)))
    posted = publishable.card_record(payload, _TopicOnly())
    posted["closes"] = (now + timedelta(seconds=config.APPROVAL_TIMEOUT_SECONDS)).isoformat()
    posted["copy"].update({f"alt.instagram.{n}": "A carved stone stair winds down into a dark hall. " * 4
                           for n in range(1, 11)})
    return TelegramApprovalBot.format_card_text({**payload, "_publish_copy": posted}, "run_alt"), posted


@pytest.mark.parametrize("zone", ["America/Edmonton", "America/New_York"])
@pytest.mark.parametrize("hour", range(24))
def test_a_full_card_keeps_its_also_posted_count_at_every_hour(monkeypatch, zone, hour):
    monkeypatch.setattr(config, "TIMEZONE", zone)
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    now = datetime(2026, 12, 19, hour, 30, tzinfo=UTC)
    card, posted = _full_card(monkeypatch, now)
    assert "📤 <b>Also posted:</b> <i>" in card and " items in the reply</i>" in card
    assert "🗓 <b>Slot:</b> posted as soon as you approve · <b>review closes</b>" in card
    assert _tg_len(card) <= PAGE_ABOVE and needs_publish_reply(card, posted)
    # r5: the close's forms (CLOSE_FORMS) are a ladder, whole first; tests/test_r5_card_close_ladder.py sweeps it
    assert any(_schedule_line(posted, form) in card for form in CLOSE_FORMS[:-1])   # the count's room: not compact


def test_the_close_crosses_the_audience_day_for_one_hour_in_production_zone(monkeypatch):
    """The case CI met at 17:30Z: the close (05:30Z) is Saturday 23:30 in Alberta, Sunday 00:30 in New York. The whole
    line would cost the count. r5: both zones without the word "audience" are enough here (r4 last review F1-2: the
    operator's zone alone dropped an audience time that fitted)."""
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    card, posted = _full_card(monkeypatch, datetime(2026, 12, 19, 17, 30, tzinfo=UTC))
    assert "(Sun 00:30 EST audience)" in _schedule_line(posted)
    assert _schedule_line(posted, "zones") in card and _schedule_line(posted) not in card
    assert "review closes</b> Sat 19 Dec 23:30 ABT (Sun 00:30 EST)\n" in card
    later, _ = _full_card(monkeypatch, datetime(2026, 12, 19, 18, 30, tzinfo=UTC))   # the same day in both zones
    assert "review closes</b> Sun 20 Dec 00:30 ABT (01:30 EST audience)\n" in later
