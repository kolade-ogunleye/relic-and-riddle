"""rc102: the number check reads a number in words as the same figure in digits, in the facts and in the copy
(src/number_words.py). A title saying "Over 100" was refused four times because its fact says "over one hundred"."""
import json
from pathlib import Path

import pytest

from src import number_words, trace_check

SHEETS = Path(__file__).resolve().parent.parent / "data" / "fact_sheets"


def _facts(*statements):
    return {"facts": [{"id": f"f{n}", "statement": s, "hedge": "", "evidence": [], "disputed": False}
                      for n, s in enumerate(statements)]}


DODECAHEDRA = _facts("Over one hundred Roman dodecahedra have been discovered, dating from the 2nd to the 4th "
                     "centuries AD.")


def _check(sheet, text, where="narration"):
    return trace_check.untraced_numbers({}, sheet, [(where, text)])


@pytest.mark.parametrize("text, values", [
    ("Over one hundred found", [100]), ("OVER A HUNDRED FOUND", [100]), ("one hundred and five", [105]),
    ("two thousand and twenty-five", [2025]), ("two hundred and fifty-five thousand", [255_000]),
    ("one million two hundred thousand and six", [1_200_006]), ("eighteen hundred", [1800]),
    ("a dozen, two dozen, half a dozen, dozens", [12, 24, 6]),
    ("half a million; a million and a half; two and a half million", [500_000, 1_500_000, 2_500_000]),
    ("20 million people, 1.5 billion years", [20e6, 1.5e9]), ("three point five metres", [3.5]),
    ("twenty to thirty feet, sixty and eighty metres", [20, 30, 60, 80]),
    ("nineteen sixty-three, nineteen oh-two, ten sixty-six", [1963, 1902, 1066]),
    ("twelve twenty-foot statues", [12, 20]), ("one metre high, a one-mile wall", [1, 1]),
    ("No one knew. One of them, the one that fell, stood one by one.", []),
    ("the first king, a second later, a third of it, one-third, two thirds, three quarters, a fifth", []),
    ("hundreds, a few hundred, several thousand, twice, both", []),
    ("the first century, fifth and sixth century's, twenty-first century, seventeenth-century",
     [1, 5, 6, 21, 17]),
    ("the twelfth statue", [12]), ("", [])])
def test_what_a_number_in_words_says(text, values):
    assert [s.readings[0] for s in number_words.said(text)] == values


def test_the_title_that_was_refused_passes_and_so_does_the_reverse():
    for text in ("Over 100 Roman Dodecahedra, and No Roman Account of Them", "Over one hundred, over a hundred",
                 "OVER ONE HUNDRED FOUND"):
        assert _check(DODECAHEDRA, text, "title") == []
    assert _check(_facts("Over 100 have been found."), "Over one hundred have been found.") == []


@pytest.mark.parametrize("text", ["Over 200 found", "Over two hundred found", "Over a thousand found",
                                  "Two dozen found", "Half a million found", "Found in the sixth century",
                                  "Built nineteen sixty-three"])
def test_a_wrong_number_stays_refused_in_digits_and_in_words(text):
    assert len(_check(DODECAHEDRA, text)) == 1


@pytest.mark.parametrize("fact, right, wrong", [
    ("It holds 20,000,000 litres.", ("20 million litres", "twenty million litres"), ("20 thousand litres",)),
    ("Half a million people came.", ("500,000 people",), ("5,000,000 people", "five million people")),
    ("A dozen ships sank.", ("12 ships", "twelve ships"), ("13 ships", "thirteen ships", "two dozen ships")),
    ("Between twenty and thirty rooms remain.", ("20 to 30 rooms",), ("50 rooms", "fifty rooms")),
    ("It has 18 levels.", ("eighteen levels",), ("eight levels",)),
    ("The wall is 30 metres high.", ("thirty metres", "about ninety-eight feet"), ("three metres", "sixty feet"))])
def test_both_ways_and_with_other_units(fact, right, wrong):
    sheet = _facts(fact)
    assert [t for t in right if _check(sheet, t)] == [] and [t for t in wrong if not _check(sheet, t)] == []


def test_a_small_count_that_is_no_figure_of_the_facts_is_left_to_the_checking_model():
    """All said by scripts that passed (2026-12: 89 scripts with their sheets)."""
    for text in ("No two are alike", "Swipe through seven slides", "TWO RIVAL DATES", "heavier than three jumbo jets",
                 "twelve-sided relics"):
        assert _check(DODECAHEDRA, text) == []


@pytest.mark.parametrize("name, right, wrong", [
    ("richat_structure_sahara_eye", ("It cooled ninety-four to one hundred and four million years ago.",
                                     "94 to 104 million years old", "about one hundred million years ago",
                                     "forty kilometres across"),
     ("It cooled two hundred million years ago.", "two thousand kilometres across")),
    ("nazca_lines_runway_paradox", ("More than eight hundred straight lines.", "for over two thousand years",
                                    "for over a thousand years",
                                    "in the 21st century", "one hundred and thirty-four metres"),
     ("More than nine hundred straight lines.", "for over five thousand years",
      "less than a thousand years", "in the eleventh century")),
    ("wieliczka_salt_mine", ("from the 13th century", "from the thirteenth century"), ("from the fifth century",))])
def test_on_real_sheets(name, right, wrong):
    sheet = json.loads((SHEETS / f"{name}.json").read_text(encoding="utf-8"))
    assert [t for t in right if _check(sheet, t)] == [] and [t for t in wrong if not _check(sheet, t)] == []
