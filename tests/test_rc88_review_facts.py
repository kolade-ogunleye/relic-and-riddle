"""rc88 (review.facts, 5 times in 3 production runs): the operator's fact corrections recurred.

Monte Albán, 21 Dec, the operator's first note: "Caption: describe the Danzantes as war prisoners, matching the
narration. Narration: call Monte Albán a Zapotec city with Olmec influence, not one inhabited by Olmecs." Both passed
the fact check: the checker took a fact of Olmec influence for Olmec inhabitants, and the caption and the narration
each traced on their own to a different fact (dancers / war prisoners), with nothing comparing the two. Two
deterministic copy checks now read the whole copy (fixture below: the first pair's shape). Review round 1 ruling: they
are advisory, a named note on the review card with each sentence quoted; they never refuse a draft or the final copy
(the attribution check gave 5 false findings in 75 real payloads before it was narrowed)."""
import html

from src import trace_check as tc
from src.telegram_bot import V2_NOTE_KEYS, TelegramApprovalBot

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
    # the facts by their own words, never by an id the operator does not see (round 2)
    assert "rest on “The carved figures were first named Danzantes,…”, the narration's on “The Danzantes slabs " \
           "depict naked, contorted…”" in told[0]["why"], told[0]["why"]
    assert "F3" not in told[0]["why"] and "F4" not in told[0]["why"]


def test_the_operators_corrected_copy_passes():
    pairs = [("narration", CORRECTED_NARRATION), ("caption", CORRECTED_CAPTION)]
    assert tc.unsupported_attributions(pairs, SHEET) == [] and tc.surface_disagreements(pairs, SHEET) == []


def test_the_check_never_refuses_on_them_and_the_review_card_names_them(monkeypatch):
    called = []

    def no_model(*a, **k):   # the model passes every claim: the copy checks alone decide nothing
        called.append(1)
        return tc.TraceReport(claims=[tc.TracedClaim(claim="x", where="narration", fact_ids=["F1"], verdict="traced",
                                                     note="ok")])
    monkeypatch.setattr(tc.free_llm, "call", no_model)
    monkeypatch.setattr(tc, "_validate_trace", lambda report, sheet: report)
    payload = {"title": "Monte Albán", "narration_script": NARRATION, "caption": CAPTION}
    sheet = {"facts": [{"hedge": "", "evidence": [], "disputed": False, "kind": "fact", **f} for f in SHEET["facts"]]}
    passed, _, _, message = tc.check(payload, sheet)
    assert called and passed, message
    assert tc.check_act(NARRATION, sheet, 1)[0]
    note = tc.copy_check_note(payload, sheet)
    assert note.startswith("🔍 Copy check: “Olmec settlers once inhabited this mountaintop above the Oaxaca Valley.” "
                           "(narration): no verified fact says the Olmec lived there; “On a levelled mountaintop in "
                           "Oaxaca, the Danzantes show dancers frozen mid-step.” (caption): another reading"), note
    assert tc.copy_check_note({"narration_script": CORRECTED_NARRATION, "caption": CORRECTED_CAPTION}, sheet) == ""
    card = html.unescape(TelegramApprovalBot._card_with_note(dict(payload, copy_check_note=note), "r", None, ""))
    assert "Copy check:" in card and "Olmec settlers once inhabited this mountaintop" in card, card
    assert "copy_check_note" in V2_NOTE_KEYS   # the V2 review panel lists it with the run's notes


def test_an_attribution_the_facts_give_or_a_question_or_a_reading_passes():
    for sentence in ("The Zapotecs founded their capital here.", "It was built by the Zapotecs.",
                     "It was home to the Zapotec elite.",   # a people's capital is where it lived
                     "Did Olmecs live here?", "Some scholars think Olmec traders lived here.",
                     "Today farmers live nearby.", "Workers built the platform.",   # no name the facts know
                     "Early carvings show Olmec influence."):
        assert tc.unsupported_attributions([("narration", sentence)], SHEET) == [], sentence
    assert tc.unsupported_attributions([("narration", "Monte Alban was built by Martians.")], SHEET)


def _sheet(*statements):
    return {"facts": [{"id": f"f{i}", "statement": s, "evidence": []} for i, s in enumerate(statements, 1)]}


# Review round 1: the five real sentences the check flagged falsely (dev and production payloads), each on a sheet
# that names what it names, and the reviewer's true sentences
REAL_PASSES = [
    ("caption", "Prehistoric builders in Paola, Malta carved this subterranean monument out of living rock.",
     _sheet("The Hypogeum lies in Paola, Malta.", "It was carved by prehistoric builders.")),
    ("graphic", "Timeline: 1954 - Gallo-Roman Museum established", _sheet("The Gallo-Roman Museum is in Tongeren.")),
    ("graphic", "Timeline: 1994 - New building opened", _sheet("A new museum building opened in Tongeren in 1994.")),
    ("story", "TOP HONORS Tongeren built an internationally acclaimed archaeological museum.",
     _sheet("Tongeren is the oldest town in Belgium.")),
    ("narration", "Later, architect Alfredo de Gregorio built a new facility in 1994.",
     _sheet("The museum reopened in 1994 in a new building by Alfredo de Gregorio.")),
    ("narration", "In 1632, Mughal emperor Shah Jahan built the mausoleum for his wife.",
     _sheet("The mausoleum was commissioned in 1632 by the Mughal emperor Shah Jahan.")),
    ("narration", "Cleopatra lived closer in time to the Moon landing than to the pyramid's construction.",
     _sheet("The pharaoh Cleopatra reigned about 2,500 years after the Great Pyramid was completed.")),
    ("narration", "Later, the Spanish occupied the city in 1521.", _sheet("The Spanish conquest came in 1521.")),
    ("narration", "Builders in Central Java raised the temple around 800.",
     _sheet("Borobudur was constructed in Central Java around 800 CE.")),
]


def test_the_real_false_findings_and_true_sentences_pass():
    for where, sentence, sheet in REAL_PASSES:
        assert tc.unsupported_attributions([(where, sentence)], sheet) == [], sentence


def test_two_surfaces_telling_one_fact_in_different_words_pass():
    pairs = [("narration", "Its Danzantes slabs depict war prisoners."),
             ("caption", "The Danzantes show naked, contorted figures.")]   # the same fact, F3: no second reading
    assert tc.surface_disagreements(pairs, SHEET) == []


def test_two_true_facts_about_one_set_are_not_two_readings():
    """Review round 1 (R3): only a fact the sheet marks as a reading makes a second one; the Nazca Lines show a
    hummingbird AND a monkey."""
    sheet = _sheet("The Nazca Lines include a hummingbird figure 93 metres long.",
                   "Among the Nazca Lines are a monkey and a spider.")
    pairs = [("narration", "The Nazca Lines depict a hummingbird 93 metres long."),
             ("caption", "The Nazca Lines show a monkey and a spider.")]
    assert tc.surface_disagreements(pairs, sheet) == []


def test_a_long_list_of_findings_never_crowds_the_card():
    """Round 2 (N1): the note quotes the first three findings and counts the rest, so the legacy review card keeps
    its narration whole within the 4,400 displayed units the reviewer measured an uncapped 12-finding note at."""
    from src.telegram_pages import shown_len
    peoples = ["Martians", "Venusians", "Atlanteans", "Lemurians", "Hyperboreans", "Selenites", "Jovians",
               "Saturnians", "Plutonians", "Arcturians", "Vegans", "Sirians"]
    narration = " ".join(f"Its {n.lower()[:-1]} wall was built by the {n} long ago, stone by stone." for n in peoples)
    payload = {"title": "Monte Albán", "narration_script": NARRATION + " " + narration, "caption": CORRECTED_CAPTION}
    assert len(tc.unsupported_attributions(tc.surfaces(payload), SHEET)) == 13
    note = tc.copy_check_note(payload, SHEET)
    assert note.count("no verified fact says") == 3 and "; and 10 more. Check these before you approve" in note
    card = TelegramApprovalBot._card_with_note(dict(payload, copy_check_note=note), "r", None, "")
    assert "[shortened:" not in card and shown_len(card) <= 4400, shown_len(card)
