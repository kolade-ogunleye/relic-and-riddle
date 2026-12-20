"""A full review card keeps its "📤 Also posted" count at every hour, booked slot or not (r5, 2026-12-19).

r4 last review F1-1: on a card with a BOOKED Reel slot (post_schedule.next_reel_slot), from 18Z in production's zone
(America/Edmonton, audience America/New_York) the review's close falls on the day after the slot, so it keeps its
full date and both zones: "Sun 20 Dec 00:30 ABT (01:30 EST audience)". The r4 compact form (the operator's zone alone)
was not short enough, and cards of 800-1200 narration words lost the count at 18-22Z. F1-2: the compact form also
dropped the close's audience time all day on many cards, where dropping the word "audience" was enough.

The slot line now takes the longest close form that leaves the count its room (telegram_bot.CLOSE_FORMS: whole, both
zones without "audience", the operator's alone); when none does, the count stays and the slot line is in the reply
under the card (needs_publish_reply). Swept: 24 hours x card sizes x booked and unbooked x both zone orders."""
from datetime import UTC, datetime, timedelta

import pytest

from src import config, post_schedule, publishable, telegram_bot
from src.telegram_bot import TelegramApprovalBot, _schedule_line, _tg_len, needs_publish_reply
from src.telegram_pages import PAGE_ABOVE
from tests.test_qf43_publishable_card import PAYLOAD, _TopicOnly

ZONES = [("America/Edmonton", "America/New_York"), ("America/New_York", "America/Edmonton")]
SIZES = [(300, 3), (729, 10), (803, 3), (840, 10), (1136, 10), (1300, 10)]


def _card(now: datetime, words: int, alts: int, booked: bool):
    payload = dict(PAYLOAD, caption="A sentence of ordinary length for the caption. " * 16 + "\n#StoneCity",
                   carousel_caption="Swipe through the rooms. " * 12, narration_script="Word " * words,
                   qa_summary="QA findings\n" + "\n".join(f"· finding {n} " + "detail " * 12 for n in range(12)))
    posted = publishable.card_record(payload, _TopicOnly())
    posted["closes"] = (now + timedelta(seconds=config.APPROVAL_TIMEOUT_SECONDS)).isoformat()
    if booked:   # the slot an Approve books now, as production's card states it
        posted["slot"] = post_schedule.next_reel_slot(now + timedelta(minutes=30)).isoformat()
        posted["posting"] = "scheduled"
    posted["copy"].update({f"alt.instagram.{n}": "A carved stone stair winds down into a dark hall. " * 4
                           for n in range(1, alts + 1)})
    payload = {**payload, "_publish_copy": posted}
    return TelegramApprovalBot.format_card_text(payload, "run_alt"), posted, payload


@pytest.mark.parametrize("booked", [True, False], ids=["booked", "unbooked"])
@pytest.mark.parametrize("operator, audience", ZONES)
def test_the_count_is_on_every_full_card_and_the_close_keeps_the_audience_time_whenever_it_fits(
        monkeypatch, operator, audience, booked):
    monkeypatch.setattr(config, "TIMEZONE", operator)
    monkeypatch.setattr(config, "POST_TIMEZONE", audience)
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    cards, missing = [], []
    for words, alts in SIZES:
        for hour in range(24):
            now = datetime(2026, 12, 19, hour, 30, tzinfo=UTC)
            card, posted, _payload = _card(now, words, alts, booked)
            case = f"{words} words, {alts} alts, {hour:02d}Z"
            assert _tg_len(card) <= PAGE_ABOVE, case
            if "📤 <b>Also posted" not in card:                     # the card as sent
                missing.append(case)
            if not any(ln.startswith("🗓 <b>") for ln in card.splitlines()):
                assert needs_publish_reply(card, posted), case    # the reply under the card has the slot line
            cards.append((case, now, words, alts, card, posted))
    assert missing == [], f"the count was lost on {len(missing)} cards: {missing[:6]}"
    # The ladder: each longer close form, laid out alone through the same card, does not keep both its line and the
    # count (else a shorter form was taken than the card needed, and an audience time that fitted was lost)
    forms = telegram_bot.CLOSE_FORMS
    shorter_than_needed, forms_used = [], set()
    for case, now, words, alts, card, posted in cards:
        lines = [_schedule_line(posted, form) for form in forms]
        shown = next((k for k, line in enumerate(lines) if line in card), len(lines))
        forms_used.add(shown)
        if shown:   # the next longer form only: a longer one still is longer text, so it fits no better
            k = shown - 1
            monkeypatch.setattr(telegram_bot, "CLOSE_FORMS", (forms[k],))
            alone, _posted, _payload = _card(now, words, alts, booked)
            monkeypatch.setattr(telegram_bot, "CLOSE_FORMS", forms)
            if lines[k] in alone and "📤 <b>Also posted" in alone:
                shorter_than_needed.append(f"{case}: {lines[k].strip()}")
    assert shorter_than_needed == [], shorter_than_needed[:6]
    # the whole line where it fits (on these full cards a booked slot's whole line never leaves the count room)
    assert 0 in forms_used or booked


def test_the_close_forms_say_the_same_instant_shorter_each_time(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    now = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)   # booked slot Sat 18:00 ABT; the review closes Sun 00:30 ABT
    _card_text, posted, _payload = _card(now, 900, 10, True)
    whole, zones, operator = (_schedule_line(posted, form).strip() for form in telegram_bot.CLOSE_FORMS)
    assert whole.endswith("review closes</b> Sun 20 Dec 00:30 ABT (01:30 EST audience)")
    assert zones.endswith("review closes</b> Sun 20 Dec 00:30 ABT (01:30 EST)")
    assert operator.endswith("review closes</b> Sun 20 Dec 00:30 ABT")
    assert all(line.startswith("🗓 <b>Slot:</b> Sat 19 Dec 18:00 ABT (19:00 EST audience)")
               for line in (whole, zones, operator))                # the slot keeps its audience time
    assert len(whole) > len(zones) > len(operator)


def test_the_production_case_at_18z_keeps_the_count(monkeypatch):
    """The reviewer's case (probe s4_after.txt): Edmonton, booked slot, 840 narration words, 18:30Z."""
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    card, _posted, _payload = _card(datetime(2026, 12, 19, 18, 30, tzinfo=UTC), 840, 3, True)
    assert "📤 <b>Also posted" in card
