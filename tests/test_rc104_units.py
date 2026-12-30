"""rc104: a mass in tonnes is said in "metric tons" with the fact's own number, on every surface.

Production, 2026-12 (the Unfinished Obelisk, four runs): code turned the source's "1090 metric tons" into "about 1,200
short tons" and handed that to the writer as the fact's US figure, so the narration, a slide and the first comment said
"short tons", and one run said the short-ton figure alone. A bare "tons" beside feet does not say which ton it is. The
sentences below are those runs' own, and the Baalbek run's, which said "metric tons" and stands.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src import trace_check
from src import unit_trace as ut

ROOT = Path(__file__).resolve().parents[1]


def _sheet(*statements, quotes=()):
    return {"facts": [{"id": f"f{i}", "statement": s, "evidence": [{"quote": q} for q in quotes]}
                      for i, s in enumerate(statements, 1)]}


OBELISK = _sheet("The obelisk is 41.75 meters long and weighs approximately 1090 metric tons.")
OBELISK_NARRATION = ("By one estimate, the stone is 137 feet, or 41.75 meters, long and weighs around 1,200 short "
                     "tons. Crews pounded out trenches along its sides to free it.")
OBELISK_BOTH = ("By one estimate, the monolithic monument stretches 137 feet, or 41.75 meters, weighing around 1,200 "
                "short tons, or 1090 metric tons.")
OBELISK_COMMENT = "By one estimate, this obelisk weighs around 1,200 short tons (1090 metric tons)."
OBELISK_SLIDE = ("HOW BIG IS IT?: By one estimate, it is 137 feet (41.75 m) long and weighs around 1,200 short tons "
                 "(1090 metric tons).")
BAALBEK = _sheet("Hajjar al-Hibla weighs 1,000 tonnes by one estimate.",
                 "A larger block lies under it, with an estimated weight of 1650 tons and a length of 19.6 metres.")
BAALBEK_NARRATION = ("Hajjar al-Hibla, at Baalbek, weighs 1,000 metric tons by one estimate and was meant for the "
                     "Temple of Jupiter. Yet Roman workers never cut it free from the bedrock, above a larger block "
                     "weighing an estimated 1,650 metric tons.")
BAALBEK_SLIDE = ("AN EVEN LARGER BLOCK: By one estimate, the block found in 2014 beneath Hajjar al-Hibla weighs 1,650 "
                 "metric tons and is about 64 feet (19.6 m) long.")
BAALBEK_CARD = "Number card: 1,650 metric tons Larger block, estimated"


def _said(pairs, sheet):
    return [(said, where) for said, where, _ in ut.loose_tons(pairs, sheet)]


# ------------------------------------------------------------------ the writer is never handed a short-ton figure
@pytest.mark.parametrize("fact", ["approximately 1090 metric tons", "nearly 1,090 tonnes", "over 6 tonnes",
                                  "1,090 to 1,168 tonnes", "800 tonnes"])
def test_a_mass_in_tonnes_has_no_short_ton_figure(fact):
    [m] = ut.measures(fact)
    assert ut.us_figure(m) == ""
    assert ut.with_us(f"It weighs {fact}.") == (f"It weighs {fact}.",)   # no second signed form in short tons


def test_the_units_block_gives_the_facts_own_number_in_metric_tons():
    note = ut.us_note(OBELISK)
    assert 'f1: "41.75 meters" = about 137 feet' in note
    assert 'f1: "approximately 1090 metric tons" = approximately 1090 metric tons' in note
    lines = note.split("<us_figures>\n")[1]
    assert "short ton" not in lines and "1,200" not in lines
    # the fact's spelling is the source's; the copy's is the American one, the number untouched
    assert 'f1: "1,090 to 1,168 tonnes" = 1,090 to 1,168 metric tons' in ut.us_note(
        _sheet("It weighs 1,090 to 1,168 tonnes."))
    assert '= over 6 metric tons' in ut.us_note(_sheet("It held over 6 tonnes of amber."))


def test_a_sheet_whose_only_measure_is_a_mass_in_tonnes_still_gets_the_rule():
    note = ut.us_note(_sheet("The block weighs 800 tonnes."))
    assert ut.US_RULE in note and 'f1: "800 tonnes" = 800 metric tons' in note
    assert ut.us_note(_sheet("It was carved from tuff in 1626.")) == ""
    assert ut.us_note(_sheet("It weighs 720 tons.")) == ""   # a bare ton: the fact does not say which; no line


def test_the_rule_asks_for_metric_tons_and_never_for_a_conversion_of_a_mass_in_tonnes():
    mass = [line for line in ut.US_RULE.split("\n- ") if "metric tons" in line]
    assert len(mass) == 1
    assert "never" in mass[0] and "short tons" in mass[0] and 'bare "tons"' in " ".join(mass[0].split())
    # every other sentence of the rule is the length rule as it was: none of them names a ton
    assert all(not re.search(r"\btonnes?\b|\btons?\b", line) for line in ut.US_RULE.split("\n- ")
               if line != mass[0])


def test_a_light_mass_keeps_its_pounds_and_lengths_keep_their_figures():
    """0 changes to the other rules: the figures rc89 pinned."""
    for fact, us in [("3 tonnes", "6,600 pounds"), ("approximately 85 metres", "approximately 280 feet"),
                     ("42 m", "138 feet"), ("41.75 meters", "about 137 feet"), ("19.6 metres", "about 64 feet"),
                     ("more than 2,150 square kilometres", "more than 830 square miles"),
                     ("13 centimetres", "5.1 inches"), ("1,200 °C", "about 2,200 degrees Fahrenheit")]:
        assert ut.us_figure(ut.measures(fact)[0]) == us, fact


def test_no_committed_sheet_is_given_a_short_ton_figure_and_every_tonne_has_its_line():
    rows = [(p.name, r) for p in sorted((ROOT / "data" / "fact_sheets").glob("*.json"))
            for r in ut.us_figures(json.loads(p.read_text(encoding="utf-8")))]
    assert len(rows) > 50
    assert [r for _, r in rows if "short ton" in r.us] == []
    kept = [(name, r.said, r.kept) for name, r in rows if r.kept]
    assert ("unfinished_obelisk_aswan.json", "nearly 1,090 tonnes", "nearly 1,090 metric tons") in kept
    assert all(not r.us and r.why == ut.NO_US_UNIT for _, r in rows if r.kept)


# ------------------------------------------------------------------ the lint: a ton that is not a metric ton
def test_the_obelisk_runs_short_tons_are_flagged_on_every_surface():
    pairs = [("narration", OBELISK_NARRATION), ("comment", OBELISK_COMMENT), ("slide", OBELISK_SLIDE)]
    assert _said(pairs, OBELISK) == [("1,200 short tons", "narration, comment, slide")]
    [(_, _, why)] = ut.loose_tons(pairs, OBELISK)
    assert "metric tons" in why
    # the form the old rule ordered ("short tons, or metric tons"): the short-ton half is flagged, the metric is not
    assert _said([("narration", OBELISK_BOTH)], OBELISK) == [("1,200 short tons", "narration")]


def test_the_baalbek_runs_metric_tons_pass_on_every_surface():
    pairs = [("narration", BAALBEK_NARRATION), ("slide", BAALBEK_SLIDE), ("graphic", BAALBEK_CARD),
             ("comment", "The obelisk weighs approximately 1090 metric tons."), ("caption", "An 800-tonne block.")]
    assert ut.loose_tons(pairs, BAALBEK) == []
    assert ut.loose_tons(pairs, OBELISK) == [] and ut.loose_tons(pairs, None) == []


@pytest.mark.parametrize("where, text, said", [
    ("narration", BAALBEK_NARRATION.replace("1,650 metric tons", "1,650 tons"), "1,650 tons"),
    ("slide", BAALBEK_SLIDE.replace("1,650 metric tons", "1,650 tons"), "1,650 tons"),
    ("graphic", BAALBEK_CARD.replace("1,650 metric tons", "1,650 tons"), "1,650 tons"),
    ("title", "The 1,650-Ton Block Rome Left Behind", "1,650-Ton"),
    ("on-screen cover", "ROME'S GIANT 1,000 TONS LEFT BEHIND", "1,000 TONS"),
    ("caption", "It weighs one ton.", "one ton"),
    ("comment", "Around 1,300 long tons of granite.", "1,300 long tons"),
    ("comment", "Around 1,200 US tons of granite.", "1,200 US tons"),
    ("comment", "Around 1,200 U.S. tons of granite.", "1,200 U.S. tons"),
    ("title", "The 1,650‑ton stone", "1,650‑ton"),
])
def test_a_bare_ton_is_flagged_wherever_it_is_said_or_drawn(where, text, said):
    assert _said([(where, text)], BAALBEK) == [(said, where)]


def test_a_ton_the_source_itself_gives_in_short_tons_stands_and_words_without_a_figure_are_no_measure():
    us_source = _sheet("The boulder weighs 340 short tons.", quotes=["a 340-short-ton granite megalith"])
    assert ut.loose_tons([("narration", "The boulder weighs 340 short tons.")], us_source) == []
    assert _said([("narration", "The boulder weighs 340 short tons, not 500 short tons.")], us_source) == [
        ("500 short tons", "narration")]
    assert ut.loose_tons([("narration", "Tons of rubble, by the ton, weighing many tons in the 1,650 tonnes."),
                          ("caption", "The Washington Monument and its 36,000 stones.")], us_source) == []


def test_the_review_card_names_the_ton_and_never_refuses_the_copy():
    """The consumer: the card's copy check (advisory), over every published surface."""
    payload = {"title": "The Obelisk", "narration_script": OBELISK_NARRATION, "caption": "A giant.",
               "first_comment": OBELISK_COMMENT,
               "carousel_slides": [{"heading": "HOW BIG IS IT?", "body": OBELISK_SLIDE.split(": ", 1)[1]}]}
    note = trace_check.copy_check_note(payload, OBELISK)
    assert "“1,200 short tons” (narration, comment, slide)" in note and "metric tons" in note
    fixed = json.loads(json.dumps(payload).replace("1,200 short tons (1090 metric tons)", "1090 metric tons")
                       .replace("1,200 short tons", "1090 metric tons"))
    assert "ton" not in trace_check.copy_check_note(fixed, OBELISK)


def test_a_conversion_in_the_evidence_is_not_the_mass_the_fact_tells_the_writer_to_say():
    sheet = json.loads((ROOT / "data/fact_sheets/unfinished_obelisk_aswan.json").read_text(encoding="utf-8"))
    assert any("1,200 short tons" in q for q in ut.fact_texts(sheet))
    payload = {"narration_script": OBELISK_NARRATION, "first_comment": OBELISK_COMMENT,
               "carousel_slides": [{"heading": "HOW BIG IS IT?", "body": OBELISK_SLIDE.split(": ", 1)[1]}]}
    assert "“1,200 short tons” (narration, comment, slide)" in trace_check.copy_check_note(payload, sheet)


@pytest.mark.parametrize("fact", ["1,090 tonnes (1,200 short tons)", "1,200 short tons (1,090 metric tons)"])
def test_a_paired_source_gives_the_writer_and_the_copy_check_the_same_metric_rule(fact):
    sheet = _sheet(fact)
    assert _said([("graphic", "1,200 short tons")], sheet) == [("1,200 short tons", "graphic")]
    assert ut.us_note(sheet).split("<us_figures>\n")[1].splitlines()[0].endswith(" = 1,090 metric tons")
    assert not ut.metric_only([("narration", "It weighs 1,090 metric tons.")], sheet)


def test_a_fact_in_short_tons_is_not_relabelled_because_a_different_fact_uses_tonnes():
    sheet = _sheet("The first stone weighs 340 short tons.", "Another weighs 308 tonnes.")
    assert not ut.loose_tons([("slide", "The first stone weighs 340 short tons.")], sheet)
    assert ut.us_figures(_sheet("It weighs 3 tonnes (3.3 short tons)."))[0].us == "6,600 pounds"


@pytest.mark.parametrize("mass", [
    "1.2 million tons", "2 MILLION TONS", "1,200+ tons", "twenty tons", "twenty-five tons",
    "one hundred and five tons", "10–20 tons", "10 to 20 tons", "3.5 million short tons",
    "1.2M tons", "3bn tons", "one point two million tons",
])
def test_the_advisory_quotes_the_whole_mass_including_scale_or_span(mass):
    assert _said([("graphic", f"It moved {mass} of stone.")], OBELISK) == [(mass, "graphic")]
    assert not _said([("graphic", "1.2 million metric tons, twenty-five tonnes and 10–20 metric tons.")], OBELISK)
