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
