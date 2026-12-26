"""rc96: "2021-23" is two years. The label of our own size comparison, "U.S. adult man (2021-23 mean)", put the figure
23 into the number check, which refused every draft of a script (production, Sanxingdui, 26 December 2026)."""
import pytest

from src import fact_sheet, reference_facts, trace_check


@pytest.mark.parametrize("text, numbers", [
    ("U.S. adult man (2021-23 mean)", [2021, 2023]), ("the war of 1914–18", [1914, 1918]),
    ("2021-2023", [2021, 2023]), ("1950-45", [1950, 45]), ("1200-50 feet", [1200, 50]), ("1,500-20", [1500, 20]),
    ("1010-15% more", [1010, 15]), ("1800-50 metres", [1800, 50]), ("in 1963", [1963]),
    ("on 1905-12-31", [1905, 12, 31]),
    ("taken 2008-09-18", [2008, 9, 18]), ("12-23 of them", [12, 23]),
])
def test_a_shortened_year_is_read_whole_and_nothing_else_is(text, numbers):
    assert fact_sheet.numbers_in(text) == numbers


def _sheet(*statements):
    return {"facts": [{"id": f"F{i}", "statement": s, "hedge": "", "evidence": [{"quote": s}]}
                      for i, s in enumerate(statements, 1)]}


def test_our_own_label_is_no_untraced_claim_and_a_wrong_number_still_is():
    person = next(r for r in reference_facts.references() if r["id"] == reference_facts.PERSON)
    line = f"Scale reference: {person['label']} = ABOUT 5 FT 9 IN"
    sheet = _sheet("The tree is 13 feet tall.", person["statement"])
    assert trace_check.untraced_numbers({}, sheet, [("graphic", line)]) == []
    wrong = trace_check.untraced_numbers({}, sheet, [("graphic", line.replace("mean", "mean of 500 men"))])
    assert wrong == ["graphic: 500 is not in the fact sheet"]


def test_a_full_date_is_no_range_of_years():
    """Review: "1905-12-31" was read as 1905 and 1912, so "It fell in 1912" passed with that date as its evidence."""
    sheet = _sheet("The tower fell on 1905-12-31.")
    assert 1912.0 not in fact_sheet.all_numbers(sheet) and 1905.0 in fact_sheet.all_numbers(sheet)
