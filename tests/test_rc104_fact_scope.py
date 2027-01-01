"""N21. A repeated regional production estimate survived both checks. All providers are offline here."""
import copy

import pytest

from src import fact_sheet, trace_check
from src.models import DraftFact

SITE = "Las Médulas"
BAD = "Las Médulas yielded an estimated five million Roman pounds of gold over 250 years."
REGIONAL = "Pliny reported 20,000 Roman pounds of gold annually for Asturia, Gallaecia and Lusitania combined."
LOCAL = "One estimate puts the output of Las Médulas at 5 to 7 tonnes of gold."
SOURCE = "https://example.org/history"


def sheet_for(text, topic="other", quote=None):
    return {"topic_id": topic, "facts": [
        {"id": "F1", "statement": text, "kind": "number", "hedge": "", "disputed": False,
         "evidence": [{"url": SOURCE, "tier": 1, "quote": quote or text}]}]}


@pytest.fixture
def agreeable(monkeypatch):
    """Both models would accept the claim, citing a real fact and quote ID."""
    calls = []

    def yes(system, prompt, schema, **kwargs):
        calls.append(prompt)
        claim = dict(claim="The mine produced gold.", where="narration", note="quoted")
        if schema is trace_check.TraceReport:
            return schema(claims=[dict(**claim, verdict="traced", fact_ids=["F1"])])
        assert schema is trace_check.EvidenceReport
        return schema(claims=[dict(**claim, verdict="hedged_ok", quote_ids=[1])])

    monkeypatch.setattr(trace_check.claude_first, "on", lambda: False)
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: False)
    monkeypatch.setattr(trace_check.free_llm, "call", yes)
    return calls


def rules(text, quote):
    draft = DraftFact(id="F1", statement=text, kind="number", quote_ids=[1], disputed=True, hedge="One estimate")
    return fact_sheet._apply_rules([draft], [{"url": SOURCE, "quote": quote, "tier": 1}], auto_hedge=True)


def test_a_repeating_source_and_a_hedge_cannot_reinstate_the_claim():
    kept, dropped = rules(BAD, BAD)
    assert not kept and "33.78" in dict(dropped)["F1"]


@pytest.mark.parametrize("claim", [
    "One quarry yielded about 32,000 tonnes annually.",
    "The three regions together yielded about 32,000 tonnes.",
])
def test_figure_keeps_both_its_population_and_period_even_on_other_topics(claim):
    source = "The three regions together yielded 32,000 tonnes a year."
    assert not rules(claim, source)[0]
    assert rules(source, source)[0]
    assert rules(claim, claim)[0]


def test_narrowing_the_number_in_a_later_caption_is_also_refused(agreeable):
    source = "The four provinces together yielded 32,000 tonnes a year."
    sheet = sheet_for(source)
    payload = {"caption": "The quarry alone yielded thirty-two thousand tonnes a year."}
    assert not trace_check.check(payload, sheet)[0]
    assert trace_check.evidence_check(payload, sheet)[0] == "fail"
    assert not agreeable
    unrelated = "A bridge weighed 32,000 pounds."
    assert rules(unrelated, source + " " + unrelated)[0]


@pytest.mark.parametrize("surface,fields", [
    ("narration", {"narration_script": BAD}),
    ("caption", {"caption": "An estimated 5,000,000 lb of gold."}),
    ("comment", {"first_comment": "Could 60,000 workers have done it?"}),
    ("title", {"title": "Sixty thousand miners"}),
    ("YouTube title", {"youtube_title": "5 million Roman pounds of gold"}),
    ("description", {"description": "They worked here for two hundred and fifty years."}),
    ("on-screen cover", {"thumbnail": {"line1": "60,000", "line2": "WORKERS"}}),
    ("slide", {"carousel_slides": [{"heading": "5 MILLION", "body": "Roman pounds of gold"}]}),
    ("carousel caption", {"carousel_caption": "20,000 pounds of gold a year at this mine."}),
    ("graphic", {"stat_cards": [{"value": "60K", "label": "MINERS"}]}),
    ("graphic", {"card_copy": ["250 years of mining"]}),
])
def test_stop_before_either_model_even_on_a_renamed_topic(agreeable, surface, fields):
    payload = {"narration_script": "At Las Medulas, miners used water.", **fields}
    sheet = sheet_for(BAD)
    for check, refusal in ((trace_check.check, False), (trace_check.evidence_check, "fail")):
        status, score, _, notes = check(payload, sheet)
        assert status == refusal and score == 0 and isinstance(notes, trace_check.Findings)
        assert any(item["where"] == surface for item in notes.items)
    assert not agreeable


def test_cached_sheet_and_its_cards_are_filtered_without_mutating_the_signed_input():
    sheet = sheet_for("The mine produced 5 million Roman pounds.", "ruina_montium")
    sheet["facts"].extend({**sheet_for(LOCAL)["facts"][0], "id": f"F{i}"} for i in range(2, 12))
    sheet["cards"] = {"counts": [{"fact_id": "F1"}, {"fact_id": "F2"}]}
    saved = copy.deepcopy(sheet)
    topic = {"id": "ruina_montium"}
    for kept in (fact_sheet.used_sheet(topic["id"], topic, sheet), fact_sheet.on_subject(sheet, topic)):
        assert kept and len(kept["facts"]) == 10
        assert kept["cards"]["counts"] == [{"fact_id": "F2"}]
        assert "33.78" in kept["dropped"][-1]["reason"]
    assert sheet == saved


def test_retained_copy_and_fresh_act_checked_but_a_correction_stays_scoped(agreeable):
    sheet = sheet_for(LOCAL, "las_medulas")
    payload = {"narration_script": BAD, "caption": LOCAL}
    with pytest.raises(trace_check.FactCheckRefused, match="33.78"):
        trace_check.confirm_readings(payload, sheet)
    assert not trace_check.trace_act(BAD, sheet, 1)[0]
    assert not trace_check.check(payload, sheet, only=[("caption", LOCAL)])[0]
    assert not agreeable
    assert trace_check.check(payload, sheet, only=[("caption", LOCAL)], alone=True)[0]
    assert trace_check.evidence_check(payload, sheet, only=[("caption", LOCAL)], alone=True)[0] == "pass"


@pytest.mark.parametrize("text,topic", [
    (LOCAL, "las_medulas"), (REGIONAL, "ruina_montium"),
    ("Miners brought the mountains down by undermining them with large quantities of water.", "ruina_montium"),
    ("The project moved 5 million cubic metres of rock.", "las_medulas"),
    ("60,000 visitors went to see the gold mine.", "las_medulas"),
    ("60,000 workers built it over 250 years.", "another_topic"),
])
def test_accurately_scoped_or_unrelated_figures_reach_both_checkers(agreeable, text, topic):
    payload = {"narration_script": text}
    sheet = sheet_for(text, topic)
    assert trace_check.check(payload, sheet)[0]
    assert trace_check.evidence_check(payload, sheet)[0] == "pass"
    assert len(agreeable) == 2
