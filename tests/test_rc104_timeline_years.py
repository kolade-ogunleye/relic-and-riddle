"""A Reel needs two different narrated timeline years before drawing its first poster."""
import pytest

from src import graphic_log, graphics


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(graphics.geo, "locate", lambda topic: None)
    monkeypatch.setattr(graphics, "render_timeline", lambda events, *a, **kw: seen.append(events))
    monkeypatch.setattr("src.card_composition.make_all", lambda *a, **kw: [])
    return seen


def timed(line):
    return [{"word": w, "start": i * 0.3} for i, w in enumerate(line.split())]


@pytest.mark.parametrize(("years", "text", "count"), [
    ([1962] * 4, "In 1962 it began. It ended in 1962.", "1 of 1"),
    ([-1479, -1458, 1922, 1979], "The unfinished stone lay there.", "0 of 4"),
    ([-1479, 1922], "By 1922 it was known.", "1 of 2"),
    ([-45, 1922], "It took 45 days in 1922.", "1 of 2"),
])
def test_unspoken_years_never_enter_drawing_and_the_review_explains_it(tmp_path, calls, years, text, count):
    plan = [{"year": y, "label": str(i)} for i, y in enumerate(years)]
    payload = {"timeline": plan, "narration_script": text}
    refused = {}
    words = timed(text)
    made = graphics.make_all(payload, {}, tmp_path, words=words, graphic_refusals=refused)
    assert not calls and not made
    graphic_log.record(payload, made, made, [], refused, words)
    assert "Timeline omitted · needs two distinct narrated years" in payload["graphics_note"]
    assert count + " planned years matched" in payload["graphics_note"]
    assert payload["timeline"] == plan and not payload["graphics_ledger"]["timeline"]["made"]


def test_the_recording_controls_a_reused_plan_and_does_not_block_other_formats(tmp_path, calls):
    years = [{"year": year, "label": str(year)} for year in (-1479, -1458, 1922, 1979)]
    payload = {"timeline": years, "narration_script": "Reigned from 1479 to 1458 BCE."}
    graphics.make_all(payload, {}, tmp_path, words=timed("Shown in 1922."))
    assert not calls
    graphics.make_all(payload, {}, tmp_path, words=timed(payload["narration_script"]))
    assert len(calls) == 1
    graphics.make_all(payload, {}, tmp_path, words=timed("Shown in 1922."), width=1920, height=1080)
    assert len(calls) == 2


def test_without_word_times_check_the_script_but_leave_an_undated_preview_alone(tmp_path, calls):
    years = [{"year": year, "label": str(year)} for year in (1754, 1932)]
    graphics.make_all({"timeline": years, "narration_script": "In 1754."}, {}, tmp_path)
    assert not calls
    graphics.make_all({"timeline": years, "narration_script": "In 1754. Later in 1932."}, {}, tmp_path)
    graphics.make_all({"timeline": years}, {}, tmp_path)
    assert len(calls) == 2


@pytest.mark.parametrize("count", ["1,754 coins", "1754 samples", "1754 feet", "1754-foot walls",
                                    "1754 meters", "1754 years", "1754 kg", "1754 bronze coins",
                                    "1754 gold pieces", "1754 people", "1754 coins", "1754 cm"])
def test_counts_do_not_become_dates_in_any_of_the_three_decisions(count):
    from src import beat_cues
    text = f"They found {count} in 1932."
    events = [{"year": 1754}, {"year": 1932}]
    words = timed(text)
    beat = beat_cues.Beat(6.0, tuple((w["word"], w["start"]) for w in words))
    assert beat_cues.year_said_at(1754, beat) is None
    assert graphic_log.timeline_omission(events, text, words)
    assert graphic_log.timeline_omission(events, text, [])
    assert not beat_cues.plan("timeline", events, beat).holds
    payload = {"timeline": events}
    graphic_log.record(payload, [], [], [], {}, words)
    assert payload["graphics_ledger"]["timeline"]["dates_matched"] == 1


def test_dates_before_nouns_and_a_later_true_year_survive():
    from src import beat_cues
    text = "They found 1986 coins. In 1986, workers returned. A 2023 soil study followed."
    words = timed(text)
    beat = beat_cues.Beat(9.0, tuple((w["word"], w["start"]) for w in words))
    assert beat_cues.year_said_at(1986, beat) == pytest.approx(1.5)
    assert beat_cues.year_said_at(2023, beat) == pytest.approx(2.7)


def test_different_labels_for_one_year_cannot_supply_both_ends_of_a_span():
    from src import beat_cues
    beat = beat_cues.Beat(6.0, (("In", 0.0), ("1962", 0.5)))
    entries = [{"year": 1962, "label": label} for label in ["Flight", "Return"]]
    assert not beat_cues.plan("timeline", entries, beat).holds


@pytest.mark.parametrize("line", [
    "From 1754 to 1932 workers mined the site.",
    "From 1754–1932 workers mined the site.",
    "Between 1754 and 1932 workers rebuilt the city.",
    "In 1754 and 1932 workers repaired the crossing.",
    "The 1754–1932 census series charts this change.",
    "In both 1754 and 1932 workers repaired the crossing.",
    "In 1754 workers began and in 1932 workers stopped.",
    "The 1754 census counted them. Another followed in 1932.",
    "From 1754 until 1932 people kept looking.",
    "A 1754 study shows why. In 1932 it was rediscovered.",
    "From 1754 to 1932.",
])
def test_a_year_can_precede_a_subject_or_modify_a_noun(line):
    from src import beat_cues
    entries = [{"year": y} for y in (1754, 1932)]
    words = timed(line)
    assert not graphic_log.timeline_omission(entries, line, words)
    assert not graphic_log.timeline_omission(entries, line, ())
    if line.count(".") == 1:
        beat = beat_cues.Beat(6.0, tuple((w["word"], w["start"]) for w in words))
        assert beat_cues.plan("timeline", entries, beat).items == (0, 1)


@pytest.mark.parametrize("line", [
    "They found 1,754 ancient gold coins in 1932.",
    "They found 1754 ancient gold coins in 1932.",
    "They found 1,754 children in 1932.",
    "In 1754 it stood 1932ft tall.",
    "The pit sank 1754cm in 1932.",
    "They needed 1754kg in 1932.",
    "In 1754 rooms, they found gold in 1932.",
    "Around 1754 feet of cable arrived in 1932.",
])
def test_a_number_with_a_unit_or_a_count_is_not_a_date(line):
    from src import beat_cues
    entries = [{"year": y} for y in (1754, 1932)]
    words = timed(line)
    assert graphic_log.timeline_omission(entries, line, words)
    beat = beat_cues.Beat(6.0, tuple((w["word"], w["start"]) for w in words))
    assert not beat_cues.plan("timeline", entries, beat).holds
