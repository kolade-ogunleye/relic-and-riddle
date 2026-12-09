"""Batch 12-09, lane L5 (item 1): a photo credit's date is not a signed figure, and a measured span keeps its unit.

Dev run #60 held the run with "Signed figures disagree": 'ESTIMATED 8–13' (the narration's "an estimated 8 to 13
micrometres", its unit lost) against '09–20' (the date inside the caption's photo credit, "Edificio en Meybod, Irán,
2016-09-20, DD 46"). Topic-agnostic: the fixtures are the run's shapes, not its subject.
"""
from __future__ import annotations

import pytest

from src import figure_gate, figures

CREDIT = ("📷 Diego Delso | “Edificio en Meybod, Irán, 2016-09-20, DD 46” | CC BY-SA 4.0 | "
          "https://commons.wikimedia.org/wiki/File:Edificio_en_Meybod,_Irán,_2016-09-20,_DD_46.jpg | "
          "https://creativecommons.org/licenses/by-sa/4.0")
RUN_60 = {
    "narration_script": "The tower's walls trap dust particles measuring an estimated 8 to 13 micrometres across.",
    "caption": "Dust particles measuring a few micrometres settle in the tower's walls\n\n" + CREDIT,
    "description": "Dust particles settle in the tower's walls.\n" + CREDIT,
    "stat_cards": [{"value": "8–13 micrometres", "label": "dust particles trapped by the tower's walls"}],
}


def test_run_60_credit_date_no_longer_contradicts_the_narration():
    assert figure_gate.contradictions(RUN_60) == []


@pytest.mark.parametrize("text", ["2016-09-20", "2016/09/20", "20.09.2016", "20/9/2016", "9/20/2016"])
def test_a_date_in_numerals_is_its_year_never_a_span(text):
    found = figures.parse(f"Taken {text}, at noon")
    assert [(f.lo, f.hi, f.unit) for f in found] == [("2016", "", "")]


def test_a_numeral_string_that_is_no_date_is_read_as_before():
    assert [(f.lo, f.hi) for f in figures.parse("2016-13-45")][0] == ("2016", "")   # month 13: no date
    assert [f.drawn() for f in figures.parse("between 1914 and 1918")] == ["1914–1918"]


@pytest.mark.parametrize("text", ["an estimated 8 to 13 micrometres", "8–13 micrometres", "8–13 µm", "8–13 μm",
                                  "8-13 microns", "8 to 13 micrometers"])
def test_a_micrometre_span_keeps_its_unit(text):
    (f,) = figures.parse(text)
    assert (f.lo, f.hi) == ("8", "13") and figures._canon(f.unit) == "MICROMETRES"


def test_the_micro_sign_is_never_read_as_metres_nor_drawn_as_a_greek_capital():
    (f,) = figures.parse("9–20 µm")
    assert f.unit == "MICROMETRES" and "Μ" not in f.drawn()
    assert figures.truth_faults("8–13 MICROMETRES", ["8–13 µm"]) == []
    assert figures.truth_faults("8–13 M", ["8–13 µm"])


@pytest.mark.parametrize("line", [
    CREDIT,
    "Photo: “Edificio en Meybod, 2016-09-20” by Diego Delso · Wikimedia Commons · CC BY-SA 4.0 "
    "creativecommons.org/licenses/by-sa/4.0 · adapted: cropped, with text added",
    "This frame: CC BY-SA 4.0 · creativecommons.org/licenses/by-sa/4.0",
    "Licence: CC0 1.0",
])
def test_credit_and_licence_lines_are_not_signed_copy(line):
    assert figure_gate.is_credit_line(line)
    assert figure_gate.without_credits(f"Walls 40 feet tall.\n{line}") == "Walls 40 feet tall."
    assert not any("2016" in t or "4.0" in t for t in figure_gate.signed_texts({"caption": line}))


def test_copy_that_mentions_a_photo_or_a_licence_is_still_signed():
    for line in ("Photo: the tower stands 40 feet tall", "The licence ran out in 1910.",
                 "Photographs from 1902 show 12 towers."):
        assert not figure_gate.is_credit_line(line)
        assert figure_gate.signed_texts({"caption": line}) == [line]


def test_a_real_micrometre_disagreement_still_flags():
    payload = {"narration_script": "Dust particles measuring an estimated 8 to 13 micrometres settle in the walls.",
               "caption": "Dust particles of 9–20 µm settle in the walls."}
    found = figure_gate.contradictions(payload)
    assert len(found) == 1 and "8–13 MICROMETRES" in found[0] and "9–20 MICROMETRES" in found[0]


def test_a_span_with_a_unit_is_never_paired_with_a_unitless_span():
    payload = {"narration_script": "Dust particles measuring an estimated 8 to 13 micrometres settle in the walls.",
               "caption": "Dust particles in the walls, rooms 9-20."}
    assert figure_gate.contradictions(payload) == []


@pytest.mark.parametrize("text, drawn", [("10/12/1500 people", "1500 PEOPLE"), ("3/4/1500 km", "1500 KM")])
def test_a_numeral_string_followed_by_a_unit_is_no_date(text, drawn):
    # review F5: the date path never swallows a following unit
    assert figures.parse(text)[-1].drawn() == drawn
