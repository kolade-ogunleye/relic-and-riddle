"""A full review card keeps its slot line at every hour, booked slot or not (r5, 2026-12-19; r5 review F1).

r4 last review F1-1: on a card with a BOOKED Reel slot (post_schedule.next_reel_slot), from 18Z in production's zone
(America/Edmonton, audience America/New_York) the review's close falls on the day after the slot, so it keeps its
full date and both zones: "Sun 20 Dec 00:30 ABT (01:30 EST audience)". F1-2: the r4 compact form (the operator's zone
alone) dropped the close's audience time on many cards where dropping the word "audience" was enough.

The slot line takes the longest close form that leaves the "📤 Also posted" count its room (telegram_bot.CLOSE_FORMS:
whole, both zones without "audience", the operator's alone). When none does, QF-43's order holds (r5 review F1): the
slot line, which holds the review's deadline and the posting time, stays on the card in the longest form that fits,
down to "compact" (each a weekday and a time in the operator's zone), and the count, which only points at the reply,
yields. Swept: 24 hours x card sizes x booked and unbooked x both zone orders."""
import re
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
def test_the_slot_line_is_on_every_full_card_in_the_longest_form_the_ladder_allows(
        monkeypatch, operator, audience, booked):
    monkeypatch.setattr(config, "TIMEZONE", operator)
    monkeypatch.setattr(config, "POST_TIMEZONE", audience)
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    forms = telegram_bot.CLOSE_FORMS
    unplaced, shorter_than_needed, lost_count, forms_used = [], [], [], set()

    def alone(form: str, now: datetime, words: int, alts: int) -> str:   # the same card with one form on the ladder
        monkeypatch.setattr(telegram_bot, "CLOSE_FORMS", (form,))
        try:
            return _card(now, words, alts, booked)[0]
        finally:
            monkeypatch.setattr(telegram_bot, "CLOSE_FORMS", forms)
    for words, alts in SIZES:
        for hour in range(24):
            now = datetime(2026, 12, 19, hour, 30, tzinfo=UTC)
            card, posted, _payload = _card(now, words, alts, booked)
            case = f"{words} words, {alts} alts, {hour:02d}Z"
            assert _tg_len(card) <= PAGE_ABOVE, case
            lines = [_schedule_line(posted, form) for form in forms]
            shown = next((k for k, line in enumerate(lines) if line in card), None)
            if shown is None:                                        # QF-43: the slot line before the count
                unplaced.append(case)
                continue
            forms_used.add(forms[shown])
            counted = "📤 <b>Also posted" in card
            if counted and shown:
                # the next longer form alone does not keep both its line and the count (a longer one still is longer
                # text, so it fits no better): the audience time is kept whenever it fits
                k = shown - 1
                text = alone(forms[k], now, words, alts)
                if lines[k] in text and "📤 <b>Also posted" in text:
                    shorter_than_needed.append(f"{case}: {lines[k].strip()}")
            if not counted:
                assert needs_publish_reply(card, posted), case     # the reply under the card has the list whole
                # the count yields only where no close form (compact aside) leaves it room: the shortest alone
                text = alone("operator", now, words, alts)
                if lines[forms.index("operator")] in text and "📤 <b>Also posted" in text:
                    lost_count.append(case)
                if shown:   # the longest form that fits: the next longer one alone is not on the card at all
                    k = shown - 1
                    if lines[k] in alone(forms[k], now, words, alts):
                        shorter_than_needed.append(f"{case}: {lines[k].strip()} fitted")
    assert lost_count == [], f"the count yielded where a close form left it room: {lost_count[:6]}"
    assert unplaced == [], f"the slot line was not on {len(unplaced)} cards: {unplaced[:6]}"
    assert shorter_than_needed == [], shorter_than_needed[:6]
    # the whole line where it fits (on these full cards a booked slot's whole line never leaves the count room)
    assert "whole" in forms_used


def test_the_close_forms_say_the_same_instant_shorter_each_time(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    now = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)   # booked slot Sat 18:00 ABT; the review closes Sun 00:30 ABT
    _operator_now(monkeypatch, now)   # the compact form names the slot by its weekday from the operator's today
    _card_text, posted, _payload = _card(now, 900, 10, True)
    whole, zones, operator, compact = (_schedule_line(posted, form).strip() for form in telegram_bot.CLOSE_FORMS)
    assert whole.endswith("review closes</b> Sun 20 Dec 00:30 ABT (01:30 EST audience)")
    assert zones.endswith("review closes</b> Sun 20 Dec 00:30 ABT (01:30 EST)")
    assert operator.endswith("review closes</b> Sun 20 Dec 00:30 ABT")
    assert all(line.startswith("🗓 <b>Slot:</b> Sat 19 Dec 18:00 ABT (19:00 EST audience)")
               for line in (whole, zones, operator))                # the slot keeps its audience time
    # the last rung: both in the operator's zone, a weekday and a time each, the label once (about 40 characters)
    assert compact == "🗓 <b>Slot:</b> Sat 18:00 ABT · <b>closes</b> Sun 00:30"
    assert len(whole) > len(zones) > len(operator) > len(compact)
    assert len(re.sub(r"<[^>]+>", "", compact)) <= 42


def _operator_now(monkeypatch, now: datetime) -> None:
    """local_time's clock fixed at `now` (the compact form names a slot by its weekday from the operator's today)."""
    from src import local_time

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now
    monkeypatch.setattr(local_time, "datetime", Fixed)


def test_the_compact_form_unbooked_on_hold_and_far_ahead(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    now = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)   # Sat 19 Dec 12:30 ABT
    _operator_now(monkeypatch, now)
    _card_text, posted, _payload = _card(now, 900, 10, False)
    assert _schedule_line(posted, "compact") == (
        "🗓 <b>Slot:</b> posted as soon as you approve · <b>closes</b> Sun 00:30 ABT\n")   # the label on the close
    held = {**posted, "scheduling_hold": "the Reel queue is full", "posting": "scheduled"}
    assert _schedule_line(held, "compact") == "🗓 <b>Waiting:</b> the Reel queue is full · <b>closes</b> Sun 00:30 ABT\n"
    far = {**posted, "slot": (now + timedelta(days=12)).isoformat(), "posting": "scheduled"}
    assert _schedule_line(far, "compact").startswith("🗓 <b>Slot:</b> Thu 31 Dec 12:30 ABT · <b>closes</b> Sun 00:30")



@pytest.mark.parametrize("days, said", [
    (0, "Sat 12:30 ABT"), (1, "Sun 12:30 ABT"), (5, "Thu 12:30 ABT"),     # this week: each weekday once
    (6, "Fri 25 Dec 12:30 ABT"), (7, "Sat 26 Dec 12:30 ABT"), (8, "Sun 27 Dec 12:30 ABT")])
def test_a_compact_slot_names_its_date_unless_it_is_within_the_operators_next_six_days(monkeypatch, days, said):
    """r5 re-review N1: at Sat 11:30 ABT with the review closing Sun 00:30, a slot next Saturday read "Sat 12:30 ABT":
    today, in an hour. The weekday alone is measured from the operator's today, not from the close."""
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    now = datetime(2026, 12, 19, 17, 30, tzinfo=UTC)   # Sat 19 Dec 11:30 ABT
    _operator_now(monkeypatch, now)
    _card_text, posted, _payload = _card(now, 900, 10, False)
    posted = {**posted, "closes": "2026-12-20T06:30:00+00:00", "posting": "scheduled",   # closes Sun 00:30 ABT
              "slot": (datetime(2026, 12, 19, 18, 30, tzinfo=UTC) + timedelta(days=days)).isoformat()}
    assert _schedule_line(posted, "compact") == f"🗓 <b>Slot:</b> {said} · <b>closes</b> Sun 00:30\n"


def test_a_card_too_full_for_every_other_form_keeps_the_compact_slot_line(monkeypatch):
    """QF-43's order on a card with no room for the slot line's longer forms (r5 review F1, a real full card at
    18-22Z with a booked slot): the compact line is on the card, the count yields to the reply, and the reply does
    not need the slot line for the card to state it."""
    from src.telegram_bot import _with_publish_lines, ai_line_room
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    _operator_now(monkeypatch, datetime(2026, 12, 19, 18, 30, tzinfo=UTC))   # the compact form reads today
    card, posted, _payload = _card(datetime(2026, 12, 19, 18, 30, tzinfo=UTC), 840, 10, True)
    bare = re.sub(r"🗓 <b>Slot:</b>[^\n]*\n", "", card, count=1)
    bare = re.sub(r"\n📤 <b>Also posted:</b>[^\n]*\n", "", bare, count=1)
    bare = re.sub(r"🤖 <b>AI transparency:</b>[^\n]*\n", "", bare, count=1)   # laid out again under the title
    compact, operator = _schedule_line(posted, "compact"), _schedule_line(posted, "operator")
    # pad the findings so the operator form no longer fits under PAGE_ABOVE and the compact one does
    pad = PAGE_ABOVE - _tg_len(bare) - ai_line_room(posted) - _tg_len(compact) - 2
    assert _tg_len(operator) - _tg_len(compact) > 4 and pad > 0
    at = bare.rindex("</blockquote>")
    full = bare[:at] + "x" * pad + bare[at:]
    laid = _with_publish_lines(full, posted, telegram_bot.CARD_PAGE_LIMIT, 0)
    assert compact in laid and _tg_len(laid) <= PAGE_ABOVE
    assert "📤 <b>Also posted" not in laid                          # the count yields: no room for both
    assert all(_schedule_line(posted, form) not in laid for form in telegram_bot.CLOSE_FORMS[:-1])


def test_the_production_case_at_18z_keeps_the_slot_line(monkeypatch):
    """The reviewer's case (probe s4_after.txt): Edmonton, booked slot, 840 narration words, 18:30Z. QF-43's order: the
    slot line is on the card; the count where the room left takes it."""
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    card, posted, _payload = _card(datetime(2026, 12, 19, 18, 30, tzinfo=UTC), 840, 3, True)
    assert any(_schedule_line(posted, form) in card for form in telegram_bot.CLOSE_FORMS)
