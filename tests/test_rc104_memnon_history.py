"""Development Colossi episodes 105, 107 and 108 presented a debated cause as fact."""

import copy

import pytest

from src import fact_scope, fb_text_supply, trace_check


MEMNON = "singing_colossi_of_memnon"
OPENING = "An earthquake broke this statue, yet visitors heard it sing at dawn."
DATED = "In 27 BC, the northern colossus at Luxor, Egypt, collapsed from the waist up."
SAFE = "The northern statue's upper tiers are a later reconstruction."


def _sheet():
    return {"topic_id": MEMNON, "facts": [
        {"id": "a", "statement": "In 27 BC, a major earthquake shattered the northern colossus."},
        {"id": "b", "statement": "Following the earthquake, the lower half was reputed to sing at dawn."},
        {"id": "c", "statement": SAFE},
    ]}


def test_the_cached_and_daily_sheets_drop_the_cause_without_mutating_the_record(monkeypatch):
    from src import fact_sheet

    sheet = _sheet()
    original = copy.deepcopy(sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda _: sheet)
    cleaned = fact_scope.filtered(sheet, {})
    assert cleaned["facts"] == [sheet["facts"][2]]
    assert fb_text_supply.sheet_of(MEMNON)["facts"] == cleaned["facts"]
    assert sheet == original


@pytest.mark.parametrize("payload", [
    {"narration_script": OPENING},
    {"narration_script": DATED},
    {"title": "An earthquake shattered the Colossus of Memnon"},
    {"caption": "The statue was broken by an earthquake."},
    {"first_comment": "When the earthquake hit, the statue fell."},
    {"carousel_caption": "The northern colossus collapsed in 27 BCE."},
    {"carousel_slides": [{"heading": "THE COLLAPSE", "body": "A quake toppled the upper half."}]},
    {"description": "Was it the wind? " + OPENING},
    {"description": "The singing is disputed. " + DATED},
])
def test_uncertain_cause_and_date_cannot_return_in_retained_copy(payload):
    with pytest.raises(trace_check.FactCheckRefused, match="cause and date"):
        trace_check.confirm_readings(payload, _sheet())


@pytest.mark.parametrize("line", [
    DATED.replace("BC", "B.C."),
    DATED.replace("BC", "B.C.E."),
    "An earthquake broke this statue, yet according to visitors, it sang at dawn.",
    "An earthquake broke this statue, but why did it sing?",
    "According to visitors it sang at dawn, but an earthquake broke the statue.",
    "The upper half was broken by a severe earthquake.",
    "The upper half was destroyed by a violent earthquake.",
    "The northern figure was toppled by a large quake.",
    "Following a violent earthquake, some accounts say the statue sang at dawn.",
    "Following the earthquake, the lower half is said to have sung at dawn.",
    "Following the earthquake, some accounts say visitors heard singing at dawn.",
    "An earthquake broke this statue and some accounts say it sang at dawn.",
    "The northern colossus collapsed in 27 B.C. Why did it sing?",
])
def test_date_and_cause_are_held_even_if_another_clause_is_uncertain(monkeypatch, line):
    from src import fact_sheet

    sheet = {"topic_id": MEMNON, "facts": [{"id": "d", "statement": line}]}
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda _: sheet)
    assert not fact_scope.filtered(sheet, {})["facts"]
    assert not fb_text_supply.sheet_of(MEMNON)["facts"]
    with pytest.raises(trace_check.FactCheckRefused, match="cause and date"):
        trace_check.confirm_readings({"narration_script": line}, sheet)


@pytest.mark.parametrize("line", [
    SAFE,
    "The upper half fell long ago.",
    "The cause of the collapse is uncertain.",
    "An earthquake may have damaged the statue.",
    "An earthquake may have cracked this statue.",
    "The statue may have been broken by an earthquake.",
    "The statue may have been destroyed by a violent earthquake.",
    "According to one account, the statue was toppled by a large quake.",
    "In 27 B.C., an earthquake may have shattered the northern statue.",
    "According to one account, the statue fell in 27 B.C.E.",
    "Did the northern statue collapse in 27 B.C.?",
    "Visitors heard it sing, but an earthquake may have cracked the statue.",
    "One account blames an earthquake for the collapse.",
    "The earthquake explanation is disputed.",
    "Did an earthquake break this statue?",
    "The southern statue is a single piece of stone.",
    "Augustus gained his title in 27 BC.",
    "The wall fell in 127 BC.",
    "Earthquake engineers measured the statue.",
])
def test_relative_chronology_and_uncertainty_remain_available(line):
    trace_check.confirm_readings({"narration_script": line}, _sheet())


def test_other_sites_keep_their_own_evidence():
    sheet = {"topic_id": "other_site", "facts": [{"id": "x", "statement": OPENING}]}
    trace_check.confirm_readings({"narration_script": OPENING}, sheet)
    assert fact_scope.filtered(sheet, {}) is sheet
