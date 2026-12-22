"""rc88 (review.facts, 5 times in 3 production runs): the operator's fact corrections recurred.

Monte Albán, 21 Dec, the operator's first note: "Caption: describe the Danzantes as war prisoners, matching the
narration. Narration: call Monte Albán a Zapotec city with Olmec influence, not one inhabited by Olmecs." Both passed
the fact check: the checker took a fact of Olmec influence for Olmec inhabitants, and the caption and the narration
each traced on their own to a different fact (dancers / war prisoners), with nothing comparing the two. Two
deterministic layers of trace_check.check now read the whole copy (fixture below: the first pair's shape)."""
from src import trace_check as tc

SHEET = {"facts": [
    {"id": "F1", "statement": "Monte Albán was founded around 500 BC by the Zapotecs as their capital in the Oaxaca "
                              "Valley."},
    {"id": "F2", "statement": "Early carvings at Monte Albán show Olmec influence in their style."},
    {"id": "F3", "statement": "The Danzantes slabs depict naked, contorted figures, widely read as slain or captured "
                              "war prisoners."},
    {"id": "F4", "statement": "The carved figures were first named Danzantes, Spanish for dancers, for their contorted "
                              "poses."},
    {"id": "F5", "statement": "Today the site is a UNESCO World Heritage Site visited by thousands."},
]}
NARRATION = ("Olmec settlers once inhabited this mountaintop above the Oaxaca Valley. Its Danzantes slabs depict war "
             "prisoners, carved for all to see. The Zapotecs founded their capital here around 500 BC.")
CAPTION = ("On a levelled mountaintop in Oaxaca, the Danzantes show dancers frozen mid-step. Built by the Zapotecs, it "
           "ruled the valley.\n#history")
# As the operator asked: a Zapotec city with Olmec influence, and the caption's slabs read as the narration reads them.
CORRECTED_NARRATION = ("A Zapotec city with Olmec influence rose on this mountaintop. Its Danzantes slabs depict war "
                       "prisoners. The Zapotecs founded their capital here around 500 BC.")
CORRECTED_CAPTION = "On a levelled mountaintop in Oaxaca, the Danzantes show war prisoners, naked and contorted."


def test_the_first_monte_alban_pair_is_caught():
    pairs = [("narration", NARRATION), ("caption", CAPTION)]
    lived = tc.unsupported_attributions(pairs, SHEET)
    assert [(f["where"], f["claim"]) for f in lived] == [
        ("narration", "Olmec settlers once inhabited this mountaintop above the Oaxaca Valley.")]
    assert "no verified fact says the Olmec lived there" in lived[0]["why"]
    told = tc.surface_disagreements(pairs, SHEET)
    assert [(f["where"], f["claim"]) for f in told] == [
        ("caption", "On a levelled mountaintop in Oaxaca, the Danzantes show dancers frozen mid-step.")]
    assert "rest on F4, the narration's on F3" in told[0]["why"]


def test_the_operators_corrected_copy_passes():
    pairs = [("narration", CORRECTED_NARRATION), ("caption", CORRECTED_CAPTION)]
    assert tc.unsupported_attributions(pairs, SHEET) == [] and tc.surface_disagreements(pairs, SHEET) == []


def test_the_whole_package_check_refuses_it_before_any_model_call(monkeypatch):
    called = []

    def no_model(*a, **k):   # the model passes every claim: only the deterministic layers can refuse
        called.append(1)
        return tc.TraceReport(claims=[tc.TracedClaim(claim="x", where="narration", fact_ids=["F1"], verdict="traced",
                                                     note="ok")])
    monkeypatch.setattr(tc.free_llm, "call", no_model)
    monkeypatch.setattr(tc, "_validate_trace", lambda report, sheet: report)
    payload = {"title": "Monte Albán", "narration_script": NARRATION, "caption": CAPTION}
    sheet = {"facts": [{"hedge": "", "evidence": [], "disputed": False, "kind": "fact", **f} for f in SHEET["facts"]]}
    passed, _, _, message = tc.check(payload, sheet)
    assert called and not passed
    assert "unsupported attribution" in str(message) and "another reading than the narration's" in str(message)


def test_an_attribution_the_facts_give_or_a_question_or_a_reading_passes():
    for sentence in ("The Zapotecs founded their capital here.", "It was built by the Zapotecs.",
                     "It was home to the Zapotec elite.",   # a people's capital is where it lived
                     "Did Olmecs live here?", "Some scholars think Olmec traders lived here.",
                     "Today farmers live nearby.", "Workers built the platform.",   # no name the facts know
                     "Early carvings show Olmec influence."):
        assert tc.unsupported_attributions([("narration", sentence)], SHEET) == [], sentence
    assert tc.unsupported_attributions([("narration", "Monte Alban was built by Martians.")], SHEET)


def test_two_surfaces_telling_one_fact_in_different_words_pass():
    pairs = [("narration", "Its Danzantes slabs depict war prisoners."),
             ("caption", "The Danzantes show naked, contorted figures.")]   # the same fact, F3: no second reading
    assert tc.surface_disagreements(pairs, SHEET) == []
