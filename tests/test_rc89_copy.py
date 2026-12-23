"""rc89 copy lane: US units a Reel can say, the "inhabited by" gap, and a trace that follows its narration.

A. A development Reel gave "approximately 85 meters" only, though the house rule and the operator's note ask for US
   units first: the writer was told both that and never to derive a figure. Code now gives it each fact's US figure
   (unit_trace.us_note), the checks read it as the fact's, and a copy left in metric only is named on the review card.
B. "Inhabited by the Olmec" passed on a fact "The Zapotec city shows Olmec influence" (it names the Olmec and a city).
C. The same run's sentence trace kept a sentence a length edit had replaced."""
import json
from pathlib import Path

import pytest

from src import figure_gate, script_engine, trace_check, visual_engine
from src import figures as figs
from src import typography
from src import unit_trace as ut
from src.models import ScriptPackage

ROOT = Path(__file__).resolve().parents[1]


def _one(text):
    [m] = ut.measures(text)
    return m


def _sheet(*facts):
    pairs = [(f, "") if isinstance(f, str) else f for f in facts]
    return {"topic_id": "t", "sources": [], "facts": [
        {"id": f"f{i}", "statement": s, "hedge": h, "disputed": bool(h), "kind": "claim", "conflicts_with": [],
         "evidence": [{"url": "https://www.example.org/a", "tier": 1, "quote": s}]}
        for i, (s, h) in enumerate(pairs, 1)]}


# ---------------------------------------------------------------- A: a rounded figure said as one
@pytest.mark.parametrize("said, fact, ok", [
    ("about 280 feet", "85 m", True), ("roughly 280 feet", "85 m", True), ("an estimated 280 feet", "85 m", True),
    ("280 feet", "85 m", False),                 # flat: 278.9 ft
    ("up to 280 feet", "85 m", True), ("over 280 feet", "85 m", False), ("over 270 feet", "85 m", False),
    ("about 281 feet", "85 m", False), ("about 275 feet", "85 m", False),   # no rounding of 278.9
    ("about 10 feet", "3 metres", True), ("about 100 feet", "30 m", True), ("about 330 feet", "100 m", True),
    ("more than 830 square miles", "more than 2,150 square kilometres", True),
    ("about 140 feet", "between 41.75 and 42 metres", False),               # a span keeps two ends
    ("about 2,200 °F", "1,200 °C", True),
])
def test_a_figure_said_as_an_approximation_may_be_rounded_but_never_wrongly(said, fact, ok):
    assert ut.faithful(_one(said), _one(fact)) is ok


@pytest.mark.parametrize("bound", ["", "about ", "roughly ", "over ", "up to ", "nearly "])
@pytest.mark.parametrize("said, fact", [("2 km", "1 mile"), ("3 feet", "1 metre"), ("2,000 lb", "1 tonne"),
                                        ("2 acres", "1 hectare"), ("7 feet", "2 metres"), ("150 ft", "42 m")])
def test_no_wrong_rounding_of_rc88_comes_back(bound, said, fact):
    assert not ut.faithful(_one(bound + said), _one(fact))


@pytest.mark.parametrize("fact, us", [
    ("approximately 85 metres", "approximately 280 feet"), ("85 metres", "about 280 feet"), ("42 m", "138 feet"),
    ("between roughly 41.75 metres and 42 metres", "roughly 137 to 138 feet"),
    ("more than 2,150 square kilometres", "more than 830 square miles"), ("up to 80 kilometres", "up to 50 miles"),
    ("over two kilometres", "over 6,500 feet"), ("8 to 9 kilometres", "about 5 to 5.6 miles"),
    ("50 square kilometers and 450 square kilometers", "about 19 to 174 square miles"),
    ("50 to 60 metres", "164 to 197 feet"), ("13 centimetres", "5.1 inches"), ("3 tonnes", "6,600 pounds"),
    ("nearly 1,090 tonnes", "about 1,200 short tons"), ("1,200 °C", "about 2,200 degrees Fahrenheit"),
    # a limit no two-digit figure is true of is said with "about" (round 2: "over 19.6 feet" is not said aloud)
    ("over 6 metres", "about 20 feet"), ("more than 10 metres", "about 33 feet"),
    ("slightly over 33 cm", "about 13 inches"), ("almost 50 kilometres", "about 31 miles"),
    ("0.5 km", "about 1,600 feet"), ("5 m", "about 16 feet"),   # 2.4 % off: never handed over flat (review R4)
    ("138 feet", ""), ("25 miles", ""),           # US units already
])
def test_code_gives_each_metric_measure_its_us_figure(fact, us):
    assert ut.us_figure(_one(fact)) == us


def test_every_ready_figure_is_one_the_checks_accept():
    for unit in ("mm", "cm", "m", "km", "m2", "km2", "ha", "m3", "litres", "grams", "kg", "tonnes", "km/h", "°C"):
        for value in ("1", "2", "3", "5", "9", "12", "18", "42", "55", "85", "100", "134", "327", "1,200", "10,000",
                      "3.5"):
            for bound in ("", "about ", "more than ", "up to "):
                fact = _one(f"{bound}{value} {unit}")
                us = ut.us_figure(fact)
                assert not us or ut.faithful(_one(us), fact), (fact, us)


@pytest.mark.parametrize("said, fact, ok", [
    ("nearly 10,000 feet", "3,060 m", False), ("almost 5 miles", "8.1 km", False),     # 10,039 ft, 5.03 mi
    # review R5: the exact path too, however fine the figure
    ("over 6,600 feet", "over 2 km", False), ("more than 3,300 feet", "more than 1 km", False),
    ("over 3,300 feet", "1 km", False), ("more than 33 feet", "more than 10 m", False),
    ("over 6,500 feet", "over 2 km", True), ("up to 20 feet", "over 6 metres", False),   # the word points the other way
    ("nearly 200 feet", "61 m", False), ("almost 101 feet", "30.8 m", False),          # 200.1 ft, 101.05 ft
    ("nearly 280 feet", "85 m", True), ("almost 5 miles", "8 km", True),               # 278.9 ft, 4.97 mi
    ("up to 200 feet", "61 m", False), ("just under 200 feet", "61 m", False), ("over 200 feet", "61 m", True),
    ("at least 280 feet", "85 m", False), ("more than 200 feet", "61 m", True)])
def test_a_limit_word_is_true_of_the_fact_or_the_checker_reads_the_copy_as_written(said, fact, ok):
    """Review R1: "nearly" and "almost" say the figure is less; they were read as "about"."""
    assert ut.faithful(_one(said), _one(fact)) is ok
    sheet, copy = _sheet(f"The shaft drops {fact}."), [("narration", f"The shaft drops {said}.")]
    assert (ut.in_fact_units(copy, sheet)[0] == copy) is not ok


OVER_6 = _sheet("The wall is over 6 metres high.")


@pytest.mark.parametrize("copy, shown", [
    ("It is about 20 feet high.", "It is over 6 metres high."),
    ("It is about 20 feet, or just over 6 meters, high.", "It is over 6 metres high."),
    ("It is just over 6 meters, or about 20 feet, high.", "It is over 6 metres high."),
    ("It is over 20 feet high.", "It is over 20 feet high."),                    # 19.7: false, so read as written
    ("It is more than 19 feet, or 6 meters, high.", "It is more than 19 feet, or 6 meters, high."),   # 3.5 % off
    # never as if the flat 6 kept its limit
    ("It is about 20 feet, or 6 meters, high.", "It is about 6 metres, or 6 meters, high.")])
def test_about_stands_for_a_limit_and_a_false_limit_never_does(copy, shown):
    [(_, got)], made = ut.in_fact_units([("narration", copy)], OVER_6)
    assert got == shown and ut.as_published(got, "narration", made) == copy


def test_one_limit_word_covers_both_figures():
    sheet = _sheet("It held over 6 tonnes of amber.")
    [(_, got)], _ = ut.in_fact_units([("narration", "It held more than 6.6 short tons, or 6 tonnes, of amber.")], sheet)
    assert got == "It held more than 6 tonnes of amber."


def test_a_slide_never_draws_a_limit_that_is_false_of_the_fact():
    payload = {"narration_script": "A wall.", "fact_sheet": OVER_6}
    assert visual_engine.evidence_faults("ABOUT 20 FEET HIGH", payload) == []
    [fault] = visual_engine.evidence_faults("OVER 20 FEET HIGH", payload)
    assert fault == "'OVER 20 FEET': not true of over 6 metres, the signed figure"
    said = dict(payload, narration_script="The wall is over 20 feet high.")      # the run's own signed words stand
    assert visual_engine.evidence_faults("OVER 20 FEET HIGH", said) == []


def test_a_flat_ready_figure_is_within_one_percent_and_a_limit_is_true():
    for unit in ("cm", "m", "km", "m2", "km2", "ha", "kg", "tonnes"):
        for value in (*range(1, 60), 75, 85, 99, 134, 327, 1090, 2150, 3060):
            for bound in ("", "nearly ", "over ", "up to "):
                fact = _one(f"{bound}{value:,} {unit}")
                us = ut.us_figure(fact)
                if us:
                    said = _one(us)
                    exact = ut._convert(value, fact.unit, said.unit)
                    figure = float(said.ends[0].replace(",", ""))
                    assert said.bound or abs(figure - exact) <= 0.01 * exact, (fact, us)
                    assert said.bound != "floor" or figure <= exact * (1 + 1e-9), (fact, us)
                    assert said.bound != "ceiling" or figure >= exact * (1 - 1e-9), (fact, us)


def test_every_measure_of_the_committed_sheets_has_a_us_figure_or_a_reason():
    rows = [r for p in sorted((ROOT / "data" / "fact_sheets").glob("*.json"))
            for r in ut.us_figures(json.loads(p.read_text(encoding="utf-8")))]
    assert len(rows) > 50
    assert all(bool(r.us) != bool(r.why) for r in rows)
    assert {r.why for r in rows if r.why} <= {ut.NO_US_UNIT, "a bare ton: the fact does not say which",
                                              "one side of a dimension pair, a rate or a part of a figure"}


def test_a_facts_own_us_figure_is_used_and_a_year_or_ratio_is_none():
    rows = ut.us_figures(_sheet(
        "The dome is 44 meters (144 feet) across.", "Built in 1626 at a ratio of 1:200.",
        "The shaft is 3 by 2.8 metres.", "Particles are 70 nanometers wide.", "It weighs 720 tons."))
    assert [(r.said, r.us) for r in rows if r.us] == [("44 meters", "144 feet")]
    # one unit style: spelled, whatever the fact wrote
    assert [r.us for r in ut.us_figures(_sheet("It spans 40 km (25 mi).", "A 6.5-centimeter (2.6-inch) layer."))] == [
        "25 miles", "2.6 inches"]
    assert [r.said for r in rows if r.why] == ["2.8 metres", "70 nanometers", "720 tons"]


@pytest.mark.parametrize("text, ends", [
    ("two kilometres", ("2",)), ("twenty-five metres", None), ("one hundred and five metres", None),
    ("16.5 centimeters by 13.2 centimeters", ("16.5",)), ("10 m by 20", None),
    ("between 178 and 186 miles, or 287 and 300 kilometers", ("178", "186"))])
def test_measures_reads_words_pairs_and_second_spans_whole(text, ends):
    found = ut.measures(text)
    assert (found[0].ends if found else None) == ends
    if "300" in text:
        assert found[1].ends == ("287", "300")


SHEET = _sheet("The city was carved from tuff.",
               ("The city extends to a depth of approximately 85 metres below the surface.",
                "by one estimate, the city extends to a depth of approximately 85 metres below the surface."))
SPOKEN = "By one estimate, the city reaches approximately 280 feet, or 85 meters, below the surface."


def test_a_measure_said_in_both_units_reaches_the_checker_as_the_facts_figure_once():
    [(_, shown)], made = ut.in_fact_units([("narration", SPOKEN)], SHEET)
    assert shown == "By one estimate, the city reaches approximately 85 metres below the surface."
    assert ut.as_published(shown, "narration", made) == SPOKEN
    assert trace_check.untraced_numbers({"narration_script": SPOKEN}, SHEET) == []
    wrong = SPOKEN.replace("85 meters", "95 meters")
    assert "95 meters" in ut.in_fact_units([("narration", wrong)], SHEET)[0][0][1]   # never hidden
    assert trace_check.untraced_numbers({"narration_script": wrong}, SHEET)


def test_the_writer_and_every_editor_are_given_the_us_figures(monkeypatch, curated_payload):
    asked = []

    def structured(system, prompt, schema, **k):
        asked.append(prompt)
        if schema is script_engine.Edits:
            return script_engine.Edits(edits=[])
        raise script_engine.LLMError("stop")
    line = '<us_figures>\nf2: "approximately 85 metres" = approximately 280 feet\n</us_figures>'
    monkeypatch.setattr(script_engine, "_structured", structured)
    engine = script_engine.ScriptEngine()
    monkeypatch.setattr(engine, "_sheet", lambda topic: SHEET)
    with pytest.raises(script_engine.LLMError):
        engine._generate_with_claude({"id": "t", "title": "T"}, "")
    engine._revise_surgically(dict(curated_payload), "x", SHEET)
    engine._with_graphics(ScriptPackage.model_validate(curated_payload), "", [], ut.us_note(SHEET))
    outline = script_engine._outline_prompt({"title": "T"}, SHEET, type("P", (), {
        "acts": 3, "words": 900, "minutes": 6, "summary": lambda self: ""})(), [])
    assert len(asked) == 3
    for prompt in (*asked, outline):
        assert line in prompt and ut.US_RULE in prompt
    assert ut.us_note(_sheet("It was carved from tuff in 1626.")) == ""   # nothing to convert: nothing said
    for rules in (script_engine.FACTS_ONLY_RULES, script_engine.REVISE_SYSTEM, script_engine.DEEP_FACT_RULES):
        assert "<us_figures>" in rules
    assert "Do not convert units" not in script_engine.DEEP_FACT_RULES


def test_an_edit_of_copy_that_says_a_disputed_figure_in_feet_is_given_its_hedge():
    assert "MANDATORY HEDGES" in script_engine.mandatory_hedges_note(SHEET, texts=["280 FEET DOWN"])


def test_a_us_figure_is_signed_for_the_slides_that_draw_it():
    """A slide's "about 280 feet" was withheld at draw when only the fact's metres were evidence."""
    payload = {"narration_script": "The city was carved from tuff.", "fact_sheet": SHEET}
    slide = "By one estimate, the city goes about 280 feet (85 m) down."
    assert visual_engine.evidence_faults(slide, payload) == []
    assert visual_engine.evidence_faults("It goes about 300 feet down.", payload)
    assert any("approximately 280 feet" in t for t in figure_gate.evidence_texts(payload))
    # the metres said beside it sign no flat figure of their own
    assert ut.in_brackets(SPOKEN) == ("By one estimate, the city reaches approximately 280 feet (85 meters) below the "
                                      "surface.")
    assert typography.spoken_units("85 METERS DOWN", SPOKEN) == typography.spoken_units(
        "85 METERS DOWN", ut.in_brackets(SPOKEN))
    assert ut.in_brackets("It took 10 feet, or 20 meters, of rope.") == "It took 10 feet, or 20 meters, of rope."


@pytest.mark.parametrize("text, unit", [("APPROXIMATELY 5.1 IN ACROSS", "IN"), ("6 IN DEEP", "IN"),
                                        ("ABOUT 5.1 IN IN DIAMETER", "IN"), ("12 in deep trenches", ""),
                                        ("18 in the city", ""), ("300 in old Cairo", "")])
def test_inches_are_read_before_the_word_that_says_what_they_measure(text, unit):
    assert figs.parse(text)[0].unit == unit


def test_a_copy_left_in_metric_only_is_named_and_a_us_one_is_not():
    metric = {"title": "T", "narration_script": "By one estimate, the city is approximately 85 meters deep.",
              "stat_cards": [{"value": "Approximately 85 m", "label": "Depth by one estimate"}]}
    metric.update(thumbnail={}, story_slides=[], carousel_slides=[], caption="", first_comment="")
    note = trace_check.copy_check_note(metric, SHEET)
    assert note == ("🔍 Copy check: “85 meters” (narration, graphic): metric only; in US units it is approximately "
                    "280 feet. Check these before you approve")
    spoken = dict(metric, narration_script=SPOKEN, stat_cards=[{"value": "About 280 ft (85 m)", "label": "Depth"}])
    assert trace_check.copy_check_note(spoken, SHEET) == ""
    # a measure the facts have no US figure for, or do not state, is no finding
    assert ut.metric_only([("narration", "The shaft is 2.8 metres wide and 90 metres long.")],
                          _sheet("The shaft is 3 by 2.8 metres.")) == []


# ---------------------------------------------------------------- B: influence is not habitation
ZAPOTEC = "Monte Alban was founded around 500 BC by the Zapotecs."
LIVED = [
    "The city was inhabited by the Olmec.", "Olmec settlers once inhabited the hilltop.",
    "It was home to the Olmec.", "It was built by the Olmec.", "The Olmecs founded the city.",
    "The hilltop was settled by Olmec farmers.", "Olmec people lived here for centuries.",
    "The plaza was constructed by Olmec builders.", "Olmec families lived on the terraces.",
    "The Olmec erected the pyramids.", "It was once home to Olmec elites.", "The Olmec dwelt here first.",
]


@pytest.mark.parametrize("fact", [
    "The Zapotec city shows Olmec influence.", "The Zapotec city traded with the Olmec.",
    "Carvings in the city are in the Olmec style.", "Olmec-style pottery was found in the city.",
    "The city was in contact with the Olmec homeland.", "Olmec art inspired the people who built the city.",
    "Olmec traders visited the Zapotec capital.", "The Zapotec capital resembled Olmec settlements.",
    "The city, built by the Zapotecs, was influenced by the Olmec.",
    "While the Olmec thrived on the coast, the city was built by the Zapotecs."])
def test_influence_trade_style_or_contact_is_no_ground_for_who_lived_or_built(fact):
    for sentence in LIVED:
        [found] = trace_check.unsupported_attributions([("narration", sentence)], _sheet(fact, ZAPOTEC))
        said = found["why"].replace("Olmecs", "Olmec").removeprefix("no verified fact says the Olmec ")
        assert said in ("lived there", "built it"), found["why"]


@pytest.mark.parametrize("sentence, fact", [
    ("It was built by the Zapotecs.", f) for f in (
        "The Zapotec rulers built the city.", "The Zapotecs, who traded widely, built the city.",
        "It is a Zapotec city.", "The Zapotec-built city covers a hill.", "The city rose under Zapotec kings.",
        "Zapotec masons raised its walls.")
] + [("It was inhabited by the Zapotecs.", f) for f in (
        "The Zapotecs lived here for a thousand years.", "It was the capital of the Zapotec civilization.",
        "The city was ruled by the Zapotecs.", "The city was occupied by the Zapotecs and later the Mixtecs.",
        "Its inhabitants were Zapotec.", "The people who lived there were Zapotecs.",
        "The Zapotecs made it their capital.")
] + [("It was built by Mohammed Adil Shah.", "The tomb was made for Mohammed Adil Shah, who ordered it in 1626.")])
def test_a_people_that_lived_in_ruled_or_built_it_passes(sentence, fact):
    assert trace_check.unsupported_attributions([("narration", sentence)], _sheet(fact)) == []


@pytest.mark.parametrize("where, text, facts", [
    ("story", "ANCIENT ENGINEERING A TEMPLE CARVED FROM A MOUNTAIN Builders carved this massive monument downward "
              "from the cliff.", ["The temple was carved from the top down."]),
    ("story", "DESERT RIDDLE GIANT FIGURES ETCHED IN PERU Ancient artisans carved vast desert figures without "
              "airplanes.", ["In Peru, Ancient Nazca artisans etched figures into the desert."]),
    ("slide", "Carved in stone: Builders carved the hall by hand.", ["The hall was cut by hand."]),
    ("narration", "Prehistoric builders carved the hall.", ["The hall dates from Prehistoric times."])])
def test_a_heading_word_or_an_adjective_is_no_people(where, text, facts):
    """Review R2: three notes on real Stories named "the MOUNTAIN Builders" and "the Ancient"."""
    assert trace_check.unsupported_attributions([(where, text)], _sheet(*facts)) == []


def test_a_people_after_a_heading_or_an_adjective_is_still_read():
    for text in ("LOST CITY IN THE CLOUDS Olmec settlers once inhabited the hilltop.",
                 "Ancient Olmec builders raised the walls.", "A lost city: The Olmec built its walls."):
        assert trace_check.unsupported_attributions([("story", text)], _sheet(
            "The Zapotec city shows Olmec influence.")), text


def test_no_fact_of_the_committed_sheets_is_noted_as_its_own_copy():
    """Every fact, said as copy, is supported by its own sheet."""
    for path in sorted((ROOT / "data" / "fact_sheets").glob("*.json")):
        sheet = json.loads(path.read_text(encoding="utf-8"))
        said = [("narration", f["statement"]) for f in sheet["facts"]]
        assert trace_check.unsupported_attributions(said, sheet) == []


# ---------------------------------------------------------------- C: the trace follows the narration
HOOK, OLD, MID, END = ("Why carve a city beneath the ground?",
                       "The complex reached its fully formed state in the Byzantine era, expanding during wars between "
                       "roughly 780 and 1180.", "It could shelter thousands of people.",
                       "Stone doors still stand below.")
NEW = "It underwent major expansion between roughly 780 and 1180."


def _rows(*pairs):
    return [{"sentence": s, "fact_ids": ids, "trace_type": "domain_fact"} for s, ids in pairs]


def test_a_length_edit_of_the_narration_alone_moves_its_trace(monkeypatch, curated_payload):
    """The run's own case: the edit's target was narration_script, which changed no other field."""
    previous = dict(curated_payload, narration_script=" ".join((HOOK, OLD, MID, END)), sentence_trace=_rows(
        (HOOK, []), (OLD, ["fact_9"]), (MID, ["fact_4"]), (END, ["fact_5"])))
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: script_engine.Edits(edits=[
        script_engine.Edit(target="narration_script", find=OLD, replace=NEW)]))
    fixed = script_engine.ScriptEngine()._revise_surgically(previous, "LENGTH: shorten it", {"facts": []})
    assert [(r.sentence, r.fact_ids) for r in fixed.sentence_trace] == [
        (HOOK, []), (NEW, ["fact_9"]), (MID, ["fact_4"]), (END, ["fact_5"])]


def test_a_sentence_replaced_by_another_fact_does_not_keep_the_old_facts_id(monkeypatch, curated_payload):
    """A text replacement rewrote the trace's sentence too, and left it on the fact it no longer states."""
    other = "Rolling stone doors sealed each level from the inside."
    previous = dict(curated_payload, narration_script=" ".join((HOOK, OLD, MID, END)), sentence_trace=_rows(
        (HOOK, []), (OLD, ["fact_9"]), (MID, ["fact_4"]), (END, ["fact_5"])))
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: script_engine.Edits(edits=[
        script_engine.Edit(find=OLD, replace=other)]))
    fixed = script_engine.ScriptEngine()._revise_surgically(previous, "x", {"facts": []})
    assert other in fixed.narration_script
    assert [r.sentence for r in fixed.sentence_trace] == [HOOK, MID, END]


@pytest.mark.parametrize("old, new, same", [
    ("Builders started work around 780.", "In 780, raiders burned the upper town.", False),        # a shared year
    ("Builders started work around 780.", "In 780, raiders killed the builders.", False),
    ("The shaft is 55 metres deep.", "A wall 55 metres long guards the gate.", False),             # another thing
    ("The shaft is 55 metres deep.", "The shaft drops about 180 feet.", True),                     # in the other unit
    ("The shaft is 55 metres deep.", "The shaft is 90 metres deep.", False),                       # another figure
    ("It could shelter thousands of people.", "Thousands of people could shelter inside.", True)])
def test_a_shared_number_alone_carries_no_fact_id(old, new, same):
    """Review R3: an empty row is honest, a wrong one is not."""
    got = script_engine.trace_following(_rows((HOOK, []), (old, ["f2"])), f"{HOOK} {old}", f"{HOOK} {new}")
    assert [(r.sentence, r.fact_ids) for r in got] == [(HOOK, [])] + ([(new, ["f2"])] if same else [])


def test_the_trace_follows_a_removed_a_joined_and_an_added_sentence():
    rows = _rows((HOOK, []), (OLD, ["f9"]), (MID, ["f4"]), (END, ["f5"]), ("A note of the writer's.", ["f7"]))
    before = " ".join((HOOK, OLD, MID, END))
    joined = "Expanding between roughly 780 and 1180, it could shelter thousands of people."
    got = script_engine.trace_following(rows, before, " ".join((HOOK, joined, "Air shafts fed it.", END)))
    assert [(r.sentence, r.fact_ids) for r in got] == [(HOOK, []), (joined, ["f9", "f4"]), (END, ["f5"]),
                                                       ("A note of the writer's.", ["f7"])]
    assert [r.sentence for r in script_engine.trace_following(rows[:4], before, " ".join((HOOK, OLD, END)))] == [
        HOOK, OLD, END]
    assert script_engine.trace_following(None, before, before) is None


def test_a_trimmed_sentence_leaves_the_trace_and_a_dropped_aside_too(curated_payload):
    payload = dict(curated_payload, narration_script=" ".join((HOOK, OLD, MID, END)), hook_sentence=HOOK,
                   closing_sentence=END, payoff_sentence=None, emphasis_words=None,
                   sentence_trace=_rows((HOOK, []), (OLD, ["f9"]), (MID, ["f4"]), (END, ["f5"])))
    out = script_engine.without_blocked_sentences(payload, f"'{MID}' (narration; untraced: none)")
    assert MID not in out["narration_script"]
    assert [r["sentence"] for r in out["sentence_trace"]] == [HOOK, OLD, END]
    aside = "It goes about 280 feet (85 m) down."
    pkg = ScriptPackage.model_validate(dict(curated_payload, narration_script=f"{HOOK} {aside} {END}",
                                            sentence_trace=_rows((aside, ["f2"]))))
    final = script_engine.ScriptEngine._finalize(pkg, {"id": "t"}, origin="claude")
    assert final["sentence_trace"][0]["sentence"] in final["narration_script"]


def test_a_caption_edit_moves_the_trace_through_the_same_reviser(monkeypatch, curated_payload):
    """QF-150's and FX-TYPE2's caption edits carried a copy of this each; the reviser they both call does it now."""
    reworded = OLD.replace("reached its fully formed state", "took its full form")
    previous = dict(curated_payload, narration_script=" ".join((HOOK, OLD, MID, END)), sentence_trace=_rows(
        (OLD, ["f9"]), (MID, ["f4"])))
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: script_engine.Edits(edits=[
        script_engine.Edit(find=OLD, replace=reworded)]))
    fixed = script_engine.ScriptEngine()._revise_surgically(previous, "CAPTION: reword it", {"facts": []})
    assert [(r.sentence, r.fact_ids) for r in fixed.sentence_trace] == [(reworded, ["f9"]), (MID, ["f4"])]


# ---------------------------------------------------------------- a false limit, on every surface (review R5, R6)
FALSE_LIMITS = [("over 20 feet", "over 6 metres", "about 20 feet"), ("over 6,600 feet", "over 2 km", "over 6,500 feet"),
                ("more than 3,300 feet", "more than 1 km", "about 3,300 feet"),
                ("over 3,300 feet", "1 km", "3,300 feet"), ("up to 20 feet", "over 6 metres", "about 20 feet"),
                ("nearly 20 feet", "over 6 metres", "about 20 feet")]
SURFACES = {
    "title": lambda t: {"title": t}, "narration": lambda t: {"narration_script": t},
    "caption": lambda t: {"caption": t},
    "carousel caption": lambda t: {"carousel_caption": t}, "comment": lambda t: {"first_comment": t},
    "on-screen cover": lambda t: {"thumbnail": {"line1": t}}, "description": lambda t: {"description": t},
    "story": lambda t: {"story_slides": [{"kicker": "K", "line1": "L", "line2": "M", "body": t}]},
    "slide": lambda t: {"carousel_slides": [{"heading": "H", "body": t}]},
    "graphic": lambda t: {"stat_cards": [{"value": t, "label": "long"}]}}


@pytest.mark.parametrize("where", sorted(SURFACES))
@pytest.mark.parametrize("said, fact, true", FALSE_LIMITS)
def test_a_false_limit_is_refused_on_every_surface_with_the_figure_to_say(where, said, fact, true):
    sheet = _sheet(f"The wall runs {fact}.")
    payload = {"narration_script": "The wall stands.", **SURFACES[where](f"It runs {said}.")}
    faults = [p for p in trace_check.untraced_numbers(payload, sheet) if "not true of the fact" in p]
    assert faults == [f"{where}: {said} is not true of the fact ({fact}); say {true} instead"]
    fixed = {"narration_script": "The wall stands.", **SURFACES[where](f"It runs {true}.")}
    assert trace_check.untraced_numbers(fixed, sheet) == []            # what the finding asks for passes at once


@pytest.mark.parametrize("said, fact, true", FALSE_LIMITS)
def test_a_false_limit_is_never_drawn_nor_a_headline(said, fact, true, curated_payload):
    sheet = _sheet(f"The wall runs {fact}.")
    payload = {"narration_script": "The wall stands.", "fact_sheet": sheet}
    for surface, field in (("slide", "body"), ("number card", "value"), ("cover", "line1")):
        _, withheld = visual_engine.gate_drawn({field: said.upper()}, payload, surface)
        assert withheld, (surface, said)
        assert visual_engine.gate_drawn({field: true.upper()}, payload, surface)[1] == [], (surface, true)
    for key, value in (("title", said), ("thumbnail", {"line1": said.upper()})):
        assert figure_gate.headline_faults({**payload, key: value}), (key, said)
    assert figure_gate.headline_faults({**payload, "title": true}) == []
    pkg = ScriptPackage.model_validate(dict(curated_payload, narration_script="The wall stands.", title=said,
                                            stat_cards=None, scale_fact=None, cross_section=None))
    [title] = [p for p in script_engine.headline_problems(pkg, sheet) if p.startswith("Headline figure in the title")]
    assert f"say {true}" in title


def test_a_limit_off_by_a_hair_is_left_to_the_checker_and_never_offered():
    """Two real Reels said "almost 31 miles" for almost 50 kilometres (31.07): not refused in code, not rewritten."""
    sheet, copy = _sheet("It spans almost 50 kilometres."), [("narration", "It spans almost 31 miles.")]
    assert trace_check.untraced_numbers({"narration_script": copy[0][1]}, sheet) == []
    assert ut.in_fact_units(copy, sheet)[0] == copy
    assert [r.us for r in ut.us_figures(sheet)] == ["about 31 miles"]


def test_a_limit_the_facts_or_a_quote_state_themselves_is_left_to_the_checker():
    sheet = _sheet("The wall is over 6 metres high.")
    sheet["facts"][0]["evidence"][0]["quote"] = "a wall over 20 feet (6 m) high"
    assert trace_check.untraced_numbers({"narration_script": "It is over 20 feet high."}, sheet) == []
    # a figure of another size or kind is no conversion of it
    assert ut.false_limits("It is over 40 feet long and over 20 pounds.", ["The wall is over 6 metres high."]) == []


def test_the_writers_own_figures_are_never_refused():
    """Every ready figure of every committed sheet, said alone and with the fact's own words beside it."""
    for path in sorted((ROOT / "data" / "fact_sheets").glob("*.json")):
        sheet = json.loads(path.read_text(encoding="utf-8"))
        for row in (r for r in ut.us_figures(sheet) if r.us):
            for text in (f"It is {row.us}.", f"It is {row.us}, or {row.said}, in all.",
                         f"It is {row.us} ({row.said})."):
                assert trace_check.untraced_numbers({"narration_script": text}, sheet) == [], (path.name, text)
