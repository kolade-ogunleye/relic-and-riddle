"""rc88 A: a faithful unit conversion traces to its fact (production, Unfinished Obelisk of Aswan, 2026-12-21).

The run was stopped: "REJECTED by fact checker: 3 untraceable claim(s): 'Surveys place the completed monument's length
between roughly 137 feet and 138 feet.' (narration; untraced: Fact-3 prescribes the span in metres ('between roughly
41.75 metres and 42 metres'); converting to a derived/rounded figure in feet is not stated in the fact sheet.)", and the
same for the slide and the graphic. The writer is told to give US units first (script_engine.SYSTEM); the checking
model judged the conversion itself. A conversion is now decided in code (src/unit_trace.py): an exact one, rounded no
more coarsely than the fact states it, is shown to the checker as the fact's own figure. The checker here is a fake
that refuses any figure in feet, as production's did."""

import json
import re
from pathlib import Path

import pytest

from src import free_llm, trace_check
from src import unit_trace as ut

FACT_3 = "Surveys place the completed obelisk's length between roughly 41.75 metres and 42 metres."
SHEET = {"topic_id": "unfinished_obelisk_aswan", "facts": [
    {"id": "fact-3", "statement": FACT_3, "kind": "claim", "disputed": False, "hedge": "",
     "evidence": [{"url": "https://www.example.org/obelisk", "tier": 1,
                   "quote": "The obelisk would have measured between 41.75 m and 42 m."}]},
    {"id": "fact-4", "statement": "Had it been finished, the kiln beside it reached 1,200 °C.", "kind": "claim",
     "disputed": False, "hedge": "",
     "evidence": [{"url": "https://www.example.org/kiln", "tier": 1, "quote": "It reached 1,200 °C."}]}]}
# Production's three refused claims (narration, slide, graphic: the scale graphic's line as the checker reads it)
NARRATION = "Surveys place the completed monument's length between roughly 137 feet and 138 feet."
SLIDE = "Surveyed completed length: roughly 137-138 ft"
GRAPHIC = "Scale graphic: Surveyed completed length: roughly 137-138 ft"


def _fact(text: str) -> ut.Measure:
    [m] = ut.measures(text)
    return m


@pytest.mark.parametrize("said", ["between roughly 137 feet and 138 feet", "roughly 137-138 ft", "137–138 ft",
                                  "137 to 138 feet", "between 137 and 138 feet"])
def test_the_obelisk_span_in_feet_is_a_faithful_conversion(said):
    assert ut.faithful(_fact(said), _fact(FACT_3))


@pytest.mark.parametrize("said, why", [
    ("140 feet", "one figure for a span"),
    ("137-140 ft", "the far end wrong (137.8 ft)"),
    ("roughly 140 ft", "one figure for a span"),
    ("150 feet", "wrong"),
    ("130-140 ft", "over-rounded: a step of 10 ft for a span stated to the metre (3.28 ft)"),
    ("136-138 ft", "the near end wrong (136.98 ft)"),
])
def test_a_wrong_or_over_rounded_conversion_is_not(said, why):
    assert not ut.faithful(_fact(said), _fact(FACT_3)), why


@pytest.mark.parametrize("said, fact, ok", [
    ("138 feet", "42 metres", True),           # 137.80 ft, to the foot: finer than the metre
    ("42 metres", "138 feet", False),          # 42.06 m, but to the metre: coarser than the foot
    ("137 feet", "41.75 metres", False),       # one figure stated to the centimetre: 137 ft is coarser
    ("136.98 feet", "41.75 metres", True),
    ("2,192 °F", "1,200 °C", True), ("2,190 °F", "1,200 °C", False),
    ("-22 °F", "-30 °C", True), ("-22 °F", "−30 °C", True), ("22 °F", "-30 °C", False),
    ("about 2.501 km²", "618 acres", True), ("2.5 km²", "618 acres", False),
    ("about 2.5 km²", "618 acres", True),     # rc89: a figure said as rounded
    ("10,764 square feet", "1,000 square metres", True),
    ("1,320.9 gallons", "5,000 litres", True), ("1,321 gallons", "5,000 litres", False),
    ("1,300 gallons", "5 m³", True), ("1,321 gallons", "5 m³", False),     # 3 tonnes' kind of case: too fine
    ("2,403,000 lb", "1,090 tonnes", True), ("2,403,039 lb", "1,090 tonnes", False),
    ("1,090 tonnes", "2,403,039 lb", False),
    ("6,600 pounds", "3 tonnes", True), ("6,614 pounds", "3 tonnes", False),
    ("40.2 km/h", "25 mph", True), ("40 km/h", "25 mph", False),          # "40" may be to the ten
    ("25 mph", "40.2 km/h", False),
    ("280 feet", "85 m", False),              # 278.9 ft
    ("85 m", "85 metres", False),             # the same unit: no conversion
])
def test_each_kind_of_unit_converts_by_the_same_rule(said, fact, ok):
    assert ut.faithful(_fact(said), _fact(fact)) is ok


@pytest.mark.parametrize("said, fact", [
    ("137.8 feet", "42 metres"), ("137.795 feet", "42 metres"), ("328.08 feet", "about 100 m"),
    ("1.6093 km", "1 mile"), ("1.609 km", "1 mile"), ("6,614 pounds", "3 tonnes"),
])
def test_a_figure_finer_than_its_fact_is_no_conversion_of_it(said, fact):
    """Review R2: a conversion may not state more than the fact does (one significant digit more at most)."""
    copy, stated = _fact(said), _fact(fact)
    assert not ut.faithful(copy, stated) and ut.over_precise(copy, stated)


@pytest.mark.parametrize("said, fact", [("138 feet", "42 metres"), ("328 feet", "about 100 m"),
                                        ("1.6 km", "1 mile")])
def test_one_more_significant_digit_is_still_the_fact(said, fact):
    assert ut.faithful(_fact(said), _fact(fact))


@pytest.mark.parametrize("text", ["a 7 ft 2 in statue", "7 feet 2 inches", "5 feet, 9 inches tall", "1/3 feet",
                                  "1½ feet", "a 33 x 66 ft hall", "10 by 20 m", "10 m per second", "5 km/day"])
def test_a_figure_read_only_in_part_is_no_measure(text):
    """Review R7: never a figure's first digits: two units, a fraction, a dimension pair, a rate is not converted."""
    assert ut.measures(text) == []
    sheet = {"facts": [{"id": "F1", "statement": "The statue is 2 m tall, the hall 10 by 20 metres, 1 m a second."}]}
    shown, made = ut.in_fact_units([("narration", text)], sheet)
    assert shown == [("narration", text)] and made == []


@pytest.mark.parametrize("text, ends", [("-30 °C", ("-30",)), ("−30 °C", ("-30",)),
                                        ("from -30 to -20 °C", ("-30", "-20")),
                                        ("137-138 ft", ("137", "138")), ("137 -138 ft", ("137", "138"))])
def test_a_sign_is_read_and_a_span_dash_is_not_one(text, ends):
    [m] = ut.measures(text)
    assert m.ends == ends


def test_a_negative_fact_is_never_shown_without_its_sign():
    """Review: "86 °F" for "−30 °C" was shown as "30 °C"; -22 °F is the conversion, shown with the fact's sign."""
    sheet = {"facts": [{"id": "F1", "statement": "Winter nights fall to −30 °C."}]}
    said = [("narration", "Nights fall to 86 °F.")]
    assert ut.in_fact_units(said, sheet)[0] == said
    shown, _ = ut.in_fact_units([("narration", "Nights fall to -22 °F.")], sheet)
    assert shown == [("narration", "Nights fall to −30 °C.")]


def _refuses_feet(seen: list):
    """A checker that refuses any figure in feet (production's verdict), and traces everything else to fact-3."""
    def call(system, prompt, schema, **k):
        seen.append(prompt)
        act = re.search(r"<act_\d+_narration>\n(.*)\n</act_", prompt, re.DOTALL)
        package = (f"[narration] {act.group(1)}" if act else
                   prompt.split("<package>\n", 1)[1].split("\n</package>", 1)[0])
        claims = []
        for line in package.splitlines():
            where, text = re.match(r"\[([^\]]+)\] (.*)", line).groups()
            feet = re.search(r"\b(feet|ft)\b", text)
            claims.append(trace_check.TracedClaim(
                claim=text, where=where, fact_ids=["fact-3"], verdict="untraced" if feet else "traced",
                note="converting to a derived figure in feet is not stated in the fact sheet" if feet else "Fact-3"))
        return trace_check.TraceReport(claims=claims)
    return call


def _payload(narration=NARRATION, slide=SLIDE):
    return {"narration_script": narration, "carousel_slides": [{"heading": "Record-breaking scale",
                                                                "body": slide.split(": ", 1)[1]}]}


def test_the_three_obelisk_claims_trace(monkeypatch):
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet(seen))
    passed, confidence, audits, message = trace_check.check(_payload(), SHEET)
    assert passed, message
    assert "137 feet" not in seen[0] and "41.75 metres and 42 metres" in seen[0]
    # the audit says the claim as published, not as the checker read it
    assert audits[0]["claim"] == NARRATION and audits[0]["verdict"] == "traced"


def _refuses_feet_anywhere(seen: list):
    """Production's verdict, as strict as it can be: every claim is refused when feet appear ANYWHERE in the prompt
    (the package, the writer's sentence trace, the checked copy), else traced."""
    def call(system, prompt, schema, **k):
        seen.append(prompt)
        feet = re.search(r"\b\d[\d,.]*\s*(feet|ft)\b", prompt)
        package = prompt.split("<package>\n", 1)[1].split("\n</package>", 1)[0]
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim=re.match(r"\[[^\]]+\] (.*)", line).group(1), where=re.match(r"\[([^\]]+)\]", line).group(1),
            fact_ids=["fact-3"], verdict="untraced" if feet else "traced", note="feet" if feet else "Fact-3")
            for line in package.splitlines()])
    return call


def test_a_real_reel_payload_traces_with_its_sentence_trace(monkeypatch):
    """Review R1: every Reel payload carries the writer's sentence trace; it showed the checker the feet."""
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet_anywhere(seen))
    payload = {**_payload(), "sentence_trace": [{"sentence": NARRATION, "fact_ids": ["fact-3"],
                                                 "trace_type": "domain_fact"}]}
    passed, _, audits, message = trace_check.check(payload, SHEET)
    assert passed, message
    trace = seen[0].split("<writer_sentence_trace>", 1)[1]
    assert "41.75 metres and 42 metres" in trace and "feet" not in trace
    assert audits[0]["claim"] == NARRATION


def test_an_edit_check_shows_the_unchanged_copy_in_the_facts_units(monkeypatch):
    """Review R1: the edit check's <checked_copy> context is converted like the package."""
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet_anywhere(seen))
    payload = {"narration_script": NARRATION + " It still lies in the quarry.", **{
        k: v for k, v in _payload().items() if k != "narration_script"}}
    passed, _, _, message = trace_check.check(payload, SHEET, only=[("narration", "It still lies in the quarry.")])
    assert passed, message
    context = seen[0].split("<checked_copy>", 1)[1].split("</checked_copy>", 1)[0]
    assert "41.75 metres and 42 metres" in context and "feet" not in context and " ft" not in context


@pytest.mark.parametrize("narration, fact, ok", [
    ("The plaza covers 10,764 square feet.", "The plaza covers 1,000 square metres.", True),
    ("The block weighs 6,600 pounds.", "The block weighs 3 tonnes.", True),
    ("The block weighs 6,614 pounds.", "The block weighs 3 tonnes.", False),     # finer than "3 tonnes"
    ("The kiln reached 2,192 °F.", "Its kiln reached 1,200 °C.", True),
    ("The cistern holds 26.4 gallons.", "The cistern holds 100 litres.", True),
    ("Trains ran at 40.2 km/h.", "Trains ran at 25 mph.", True),
    ("The obelisk is 137.8 feet long.", "The obelisk is 42 metres long.", False),
    ("The obelisk is 137.795 feet long.", "The obelisk is 42 metres long.", False),
    ("The obelisk is 138 feet long.", "The obelisk is 42 metres long.", True),
    ("Winter nights fall to 86 °F.", "Winter nights fall to −30 °C.", False),
])
def test_the_number_check_reads_the_same_rule(monkeypatch, narration, fact, ok):
    """Review R3: the number check accepts what unit_trace traces, in every kind, and refuses a finer figure."""
    sheet = {"facts": [{"id": "fact-3", "statement": fact, "kind": "claim", "disputed": False, "hedge": "",
                        "evidence": [{"url": "https://www.example.org/f", "tier": 1, "quote": fact}]}]}
    assert (trace_check.untraced_numbers({"narration_script": narration}, sheet) == []) is ok
    monkeypatch.setattr(trace_check.free_llm, "call", lambda *a, **k: trace_check.TraceReport(claims=[
        trace_check.TracedClaim(claim=narration, where="narration", fact_ids=["fact-3"], verdict="traced", note="")]))
    assert trace_check.check({"narration_script": narration}, sheet)[0] is ok


def test_the_number_check_is_no_broader_than_before_for_the_rest():
    """A bare number, or a measure no fact of its kind converts to, keeps the number check it had (+-3 %)."""
    sheet = {"facts": [{"id": "F1", "statement": "The tower is 85 metres tall and 1,200 years old.", "kind": "claim",
                        "disputed": False, "hedge": "", "evidence": []}]}
    assert trace_check.untraced_numbers({"narration_script": "It stands about 280 feet (85 m) tall."}, sheet) == []
    assert trace_check.untraced_numbers({"narration_script": "It is 1,300 years old."}, sheet) == [
        "narration: 1300 is not in the fact sheet"]


def test_the_graphic_line_traces_too():
    shown, made = ut.in_fact_units([("graphic", GRAPHIC), ("slide", SLIDE), ("narration", NARRATION)], SHEET)
    assert [t for _, t in shown] == [
        "Scale graphic: Surveyed completed length: roughly 41.75 metres and 42 metres",
        "Surveyed completed length: roughly 41.75 metres and 42 metres",
        "Surveys place the completed monument's length between roughly 41.75 metres and 42 metres."]
    assert [(c.where, c.said, c.fact_id) for c in made] == [
        ("graphic", "137-138 ft", "fact-3"), ("slide", "137-138 ft", "fact-3"),
        ("narration", "137 feet and 138 feet", "fact-3")]


@pytest.mark.parametrize("said", ["The completed monument would have measured about 140 feet.",
                                  "The completed monument would have measured roughly 150 feet."])
def test_a_wrong_conversion_stays_untraced(monkeypatch, said):
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet(seen))
    passed, _, audits, message = trace_check.check({"narration_script": said}, SHEET)
    assert not passed and "untraceable" in message
    assert said.split(" would")[0] in seen[0] and "feet" in seen[0]   # shown as written


def test_a_figure_paired_with_the_facts_own_is_left_as_written():
    text = "Surveys place its length between roughly 137 feet (41.75 m) and 138 feet (42 m)."
    shown, made = ut.in_fact_units([("narration", text)], SHEET)
    assert shown == [("narration", text)] and made == []


def test_the_act_check_and_the_evidence_check_read_the_facts_figure(monkeypatch):
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet(seen))
    ok, findings = trace_check.check_act(NARRATION, SHEET, 2)
    assert ok, findings
    asked = {}

    def structured(system, prompt, schema, **k):
        asked["prompt"] = prompt
        return trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
            claim="length between roughly 41.75 metres and 42 metres", where="narration", verdict="supported",
            quote_ids=[1], note="Q1")])
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    monkeypatch.setattr(free_llm, "structured", structured)
    status, _conf, audits, _summary = trace_check.evidence_check({"narration_script": NARRATION}, SHEET)
    assert status == "pass" and "137 feet" not in asked["prompt"]
    assert audits[0]["claim"] == "length between roughly 137 feet and 138 feet"


def test_the_review_stamps_stay_valid():
    """The checkers' instructions are unchanged: a review stamped before this change is still current
    (fact_evidence.review_rules_fingerprint hashes them)."""
    from src import fact_evidence
    assert "41.75" not in trace_check.SYSTEM and "conversion" not in trace_check.SYSTEM
    assert fact_evidence.review_rules_fingerprint() == fact_evidence.fingerprint(
        {"trace": trace_check.SYSTEM, "evidence": trace_check.EVIDENCE_SYSTEM, "citation_validation": 1})


def test_a_disputed_facts_hedge_is_read_like_its_statement():
    """Re-review fix 1: the committed Obelisk sheet's fact-3 is disputed; its statement says "around 41.75 metres"
    and the span the copy converts is in its hedge."""
    sheet = {"facts": [{"id": "fact-3", "statement": "If finished, the obelisk would have measured around 41.75 metres "
                        "in length.", "kind": "number", "disputed": True,
                        "hedge": "Surveys place the completed monument's length between roughly 41.75 metres and 42 "
                                 "metres.", "evidence": []}]}
    shown, made = ut.in_fact_units([("narration", NARRATION), ("slide", SLIDE), ("graphic", "roughly 137–138 ft")],
                                   sheet)
    assert [c.shown for c in made] == ["41.75 metres and 42 metres"] * 3
    assert all("feet" not in t and " ft" not in t for _, t in shown)


def test_the_obelisk_traces_end_to_end_on_the_committed_sheet(monkeypatch):
    """Re-review fix 1 (the reviewer's obelisk_e2e): the committed sheet, production's narration, slide and graphic,
    the writer's sentence trace, and a checker that refuses feet anywhere in the prompt."""
    sheet = json.loads((Path(__file__).resolve().parents[1] / "data" / "fact_sheets" /
                        "unfinished_obelisk_aswan.json").read_text(encoding="utf-8"))
    payload = {"narration_script": NARRATION,
               "carousel_slides": [{"heading": "Record-breaking scale", "body": SLIDE.split(": ", 1)[1]}],
               "sentence_trace": [{"sentence": NARRATION, "fact_ids": ["fact-3"], "trace_type": "domain_fact"}]}
    seen: list = []
    monkeypatch.setattr(trace_check.free_llm, "call", _refuses_feet_anywhere(seen))
    passed, _, _, message = trace_check.check(payload, sheet)
    assert passed, message
    assert not re.search(r"\b\d[\d,.–-]*\s*(feet|ft)\b", seen[0])
    assert trace_check.untraced_numbers(payload, sheet) == []
    _, made = ut.in_fact_units([("graphic", "roughly 137–138 ft")], sheet)
    assert [c.fact_id for c in made] == ["fact-3"]


@pytest.mark.parametrize("narration, fact", [
    ("The road runs 2 km.", "The road runs 1 mile."),            # 1.61 km: 24 % off
    ("The block weighs 2,000 pounds.", "The block weighs 1 tonne."),   # 2,205 lb: 9 %
    ("The plot is 2 acres.", "The plot is 1 hectare."),          # 2.47 acres: 19 %
    ("The step is 3 feet.", "The step is 1 metre."),             # 3.28 ft: 9 %
    ("The statue is 7 feet tall.", "The statue is 2 metres tall."),   # 6.56 ft: 7 %
])
def test_a_rounding_further_off_than_the_number_check_allows_never_traces(narration, fact):
    """Re-review fix 2: each end of a faithful conversion is within the number check's tolerance too; these five are
    refused by the number check, as on base."""
    sheet = {"facts": [{"id": "f1", "statement": fact, "kind": "claim", "disputed": False, "hedge": "",
                        "evidence": [{"url": "https://www.example.org/f", "tier": 1, "quote": fact}]}]}
    [m], [f] = ut.measures(narration), ut.measures(fact)
    assert not ut.faithful(m, f)
    assert ut.in_fact_units([("narration", narration)], sheet)[1] == []
    [problem] = trace_check.untraced_numbers({"narration_script": narration}, sheet)
    assert problem.endswith("is not in the fact sheet")
