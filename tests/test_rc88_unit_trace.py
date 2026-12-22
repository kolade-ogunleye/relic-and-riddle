"""rc88 A: a faithful unit conversion traces to its fact (production, Unfinished Obelisk of Aswan, 2026-12-21).

The run was stopped: "REJECTED by fact checker: 3 untraceable claim(s): 'Surveys place the completed monument's length
between roughly 137 feet and 138 feet.' (narration; untraced: Fact-3 prescribes the span in metres ('between roughly
41.75 metres and 42 metres'); converting to a derived/rounded figure in feet is not stated in the fact sheet.)", and the
same for the slide and the graphic. The writer is told to give US units first (script_engine.SYSTEM); the checking
model judged the conversion itself. A conversion is now decided in code (src/unit_trace.py): an exact one, rounded no
more coarsely than the fact states it, is shown to the checker as the fact's own figure. The checker here is a fake
that refuses any figure in feet, as production's did."""

import re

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
    ("about 2.501 km²", "618 acres", True), ("about 2.5 km²", "618 acres", False),
    ("1,320.86 gallons", "5,000 litres", True), ("1,321 gallons", "5,000 litres", False),
    ("1,321 gallons", "5 m³", True),
    ("2,403,039 lb", "1,090 tonnes", True), ("2,403,000 lb", "1,090 tonnes", False),
    ("1,090 tonnes", "2,403,039 lb", False),
    ("40 km/h", "25 mph", True), ("25 mph", "40.2 km/h", False),
    ("280 feet", "85 m", False),              # 278.9 ft
    ("85 m", "85 metres", False),             # the same unit: no conversion
])
def test_each_kind_of_unit_converts_by_the_same_rule(said, fact, ok):
    assert ut.faithful(_fact(said), _fact(fact)) is ok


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
