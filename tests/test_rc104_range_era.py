"""rc104 · A shared era in a spoken year range, including the Aswan recording."""
import pytest

from src import beat_cues as bc


def _beat(text):
    return bc.Beat(5.0, tuple((w, i * 0.4) for i, w in enumerate(text.split())))


@pytest.mark.parametrize(("line", "year", "at"), [
    ("who reigned from 1479 to 1458 BCE.", -1479, 1.2),
    ("1,479–1,458 B.C.E.", -1479, 0),
    ("(1479 — 1458 BC)", -1479, 0),
    ("about 240-218 B.C.", -240, 0.4),
    ("from 75 to 92 CE", 75, 0.4),
    ("from 75 to 92 A.D.", 75, 0.4),
])
def test_a_shared_era_reaches_the_first_year(line, year, at):
    b = _beat(line)
    assert bc.year_said_at(year, b) == pytest.approx(at)
    assert bc.year_said_at(-year, b) is None


def test_only_the_year_inside_the_cut_has_a_cue():
    b = bc.Beat(3.0, (("1479", 2.6),), ("to", "1458", "BCE."))
    assert bc.year_said_at(-1479, b) == 2.6
    assert bc.year_said_at(-1458, b) is None
    assert bc.numbers(b.words, b.after)[0].then == b.after


@pytest.mark.parametrize("line", [
    "1479. To 1458 BCE", "1479, to 1458 BCE", "1479 and 1458 BCE", "1479/1458 BCE",
    "1479 feet to 1458 BCE", "1479 to 1458 feet", "1479 to 1458", "1479th to 1458 BCE",
    "1479 to 1458 BCX", "AD 1479 to 1458 BCE", "1479 CE to 1458 BCE",
])
def test_no_era_transfer_between_unrelated_or_explicitly_dated_numbers(line):
    assert bc.year_said_at(-1479, _beat(line)) is None


def test_obelisk_timeline_fits_the_recorded_beat():
    b = bc.Beat(4.72, (("who", 0), ("reigned", 0.16), ("from", 0.48), ("1479", 0.76),
                       ("to", 1.20), ("1458", 2.28), ("BCE.", 2.64)))
    spec = [{"year": -1479, "label": "Hatshepsut's reign begins"},
            {"year": -1458, "label": "Hatshepsut's reign ends"}]
    plan = bc.plan("timeline", spec, b)
    assert plan.holds and plan.items == (0, 1)
    assert plan.starts == pytest.approx((0.76 - bc.LEAD_S, 2.28 - bc.LEAD_S))


def test_the_two_explicit_eras_still_work():
    b = _beat("from around 4000 B.C. to 2500 B.C.")
    assert bc.year_said_at(-4000, b) == pytest.approx(0.8)
    assert bc.year_said_at(-2500, b) == pytest.approx(2.0)


@pytest.mark.parametrize("previous", ["1800 BCE.", "1800 CE.", "1800 B.C.", "1800 A.D."])
def test_a_previous_sentences_era_does_not_claim_the_range(previous):
    b = _beat(f"In {previous} 1479–1458 BCE.")
    assert bc.year_said_at(-1479, b) == pytest.approx(1.2)
    assert bc.year_said_at(1479, b) is None


@pytest.mark.parametrize("line", [
    "AD: 1479 to 1458 BCE", "AD (1479–1458 BCE)", "CE: 1479 to 1458 BCE",
    "A.D.: 1479-1458 BCE", "AD, 1479–1458 BCE",
])
def test_punctuation_does_not_overrule_an_explicit_prefix(line):
    b = _beat(line)
    assert bc.year_said_at(-1479, b) is None
    assert bc.year_said_at(1479, b) == pytest.approx(0.4)
    assert not bc.plan("timeline", [{"year": -1479}, {"year": -1458}], b).holds


@pytest.mark.parametrize("text", [
    "In 1800 BCE? 1479–1458 BCE.", "In 1800 CE. (1479–1458 BCE)",
    "In 1800 CE! 1479 to 1458 BCE.", "They said “1800 BCE.” 1479–1458 BCE.",
])
def test_a_completed_dated_sentence_can_end_with_punctuation_or_quotes(text):
    b = _beat(text)
    assert bc.year_said_at(1479, b) is None
    assert bc.year_said_at(-1479, b) is not None
    assert bc.plan("timeline", [{"year": -1479}, {"year": -1458}], b).holds
