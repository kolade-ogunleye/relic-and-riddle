"""rc97: the independent review of the script ladder. Code may not drop a sentence that qualifies its neighbour; an
edit keeps the rest of the sentence, its mark and its hedge; a question that asks only a name is a label; the decision
to keep a draft at its length survives a restart."""
import json

import pytest

from src import script_edits, script_engine
from src.script_engine import Edit, Edits, hook_problems, recall_kept_length, spoken_length_problems
from src.telegram_bot import origin_label
from tests.test_rc97_script_ladder import BODY, CLOSE, HOOK, PAYOFF, SHEET, TOPIC, _package, _spent
from tests.test_rc97_script_ladder import engine as engine  # noqa: F401  the ladder's fixture

STAKE, FREE = "The door stands in a granite tomb by the river.", "Workers cut blocks nearby."


@pytest.mark.parametrize("pair", [
    ["Legend says robbers dug the tunnel.", "No early source supports this."],
    ["Muon scans measured it at 100 feet.", "Scholars still dispute that size."],
    ["The masons slept here.", "However, not every expert agrees."],
    ["One theory calls it a gap.", "Another calls it a room."],
    ["The plan needed 600 men.", "The plan was never carried out."]])
def test_code_never_drops_half_of_a_qualified_pair(pair):
    said = [HOOK, STAKE, *pair, FREE, PAYOFF, CLOSE]
    assert [said[i] for i in script_edits.spare_sentences(" ".join(said), "")] == [FREE]


def test_no_spare_sentence_drops_nothing(engine, monkeypatch):
    full = [HOOK, STAKE, "Two teams searched the walls.", "One found nothing.", "The other found the gap.", PAYOFF,
            CLOSE]
    engine.runs = lambda text: 53.4 if text == " ".join(full) else 47.0
    _spent(monkeypatch, engine, *full)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_script(TOPIC)


def test_the_sentence_least_tied_to_its_neighbours_goes_first():
    said = [HOOK, STAKE, "Granite came by river.", "Painters left red marks along every wall.", PAYOFF, CLOSE]
    assert script_edits.spare_sentences(" ".join(said), "")[0] == 3      # longer, but it shares no word


RAISED = "Builders raised the door in 2560 BC, by one estimate."


def _edited(engine, monkeypatch, sheet=SHEET, **edit):
    draft = _package(engine.payload, HOOK, BODY[0], RAISED, PAYOFF, CLOSE)
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: Edits(edits=[Edit(**edit)]))
    out = engine._revise_surgically(draft.model_dump(), "REPEAT: x", sheet)
    return script_edits.sentences(out.narration_script)[2] if out else None


@pytest.mark.parametrize("replace", ["Masons raised the door in 2560 BC", "Masons raised the door in 2560 BC."])
@pytest.mark.parametrize("number", [3, 2, None])   # right, one off, and quoted without one
def test_an_edit_that_quotes_a_part_changes_that_part_alone(engine, monkeypatch, number, replace):
    if number is None and replace.endswith("."):
        pytest.skip("a text edit is taken as written")
    assert _edited(engine, monkeypatch, target="narration_script", sentence=number,
                   find="Builders raised the door in 2560 BC", replace=replace) == RAISED.replace("Builders", "Masons")


@pytest.mark.parametrize("how", [dict(target="narration_script", sentence=3, find=""), dict(find=RAISED)])
def test_a_replaced_sentence_keeps_its_mark_or_is_refused(engine, monkeypatch, how):
    assert _edited(engine, monkeypatch, replace="Masons raised the door", **how) == "Masons raised the door."
    assert _edited(engine, monkeypatch, replace="Masons raised the door in the", **how) is None


def test_an_edit_that_takes_the_hedge_off_a_disputed_figure_is_refused(engine, monkeypatch):
    fact = {"id": "f1", "statement": "The door was raised in 2560 BC.", "disputed": True, "evidence": [],
            "hedge": "By one estimate, the door was raised in 2560 BC."}
    flat = dict(target="narration_script", sentence=3, find="", replace="Masons raised the door in 2560 BC.")
    monkeypatch.setattr(script_engine.fact_sheet, "as_prompt", lambda sheet: "facts")
    assert _edited(engine, monkeypatch, {**SHEET, "facts": [fact]}, **flat) is None
    assert _edited(engine, monkeypatch, {**SHEET, "facts": [{**fact, "disputed": False}]}, **flat) == flat["replace"]


@pytest.mark.parametrize("text, label", [
    ("What is the Stone Tower?", True), ("What is a ziggurat?", True), ("Who was the pharaoh Khufu?", True),
    ("What's the Eye of the Desert?", True), ("What is trepanation?", True), ("Where is the Stone Tower?", True),
    ("How was an unknown void found?", False), ("What is the oldest door?", False), ("What is hidden here?", False),
    ("Where was the treasure buried?", False), ("What is the Stone Tower made of?", False),
    ("Who was the first to enter?", False), ("What was the king hiding?", False)])
def test_a_question_that_asks_only_a_name_is_a_label(text, label):
    assert any("opens on a label" in p for p in hook_problems(text + " It was dug by hand.")) is label


@pytest.mark.parametrize("last, mark", [
    ("And how did they lift it", "?"), ("So was it ever a tomb", "?"), ("But the door stayed shut", "."),
    ("What was once a quarry is now a tomb", ""), ("Who built it nobody knows", "")])
def test_the_last_sentence_takes_the_mark_its_words_ask_for(last, mark):
    assert script_edits.closed(f"{HOOK} {last}", last) == f"{HOOK} {last}{mark}"


def test_a_draft_kept_at_its_length_stays_kept_after_a_restart(engine, monkeypatch):
    engine.runs, engine.paces = (lambda text: 43.0), (0.975, 1.05)
    _spent(monkeypatch, engine, HOOK, *BODY, PAYOFF, CLOSE)
    saved = json.loads(json.dumps(engine.generate_script(TOPIC)))
    script_engine._near_misses_kept.clear()                               # the process is gone
    pkg = script_engine.ScriptPackage.model_validate(saved)
    assert spoken_length_problems(pkg)
    recall_kept_length({**saved, "narration_script": saved["narration_script"] + " More."})
    assert spoken_length_problems(pkg)                                    # other words: no decision about them
    recall_kept_length(saved)
    assert spoken_length_problems(pkg) == []
    engine.runs = lambda text: 40.0
    assert spoken_length_problems(pkg)                                    # the limits stand


@pytest.mark.parametrize("claim", ["Builders burned the tomb in 1200 BC. They then buried it in sand.",
                                   "The bones of St. Peter were burned at the gate."])
def test_a_claim_of_two_sentences_or_with_an_abbreviation_is_found(claim):
    finding = f"'{claim}' (narration; not on the sheet)"
    old = {"narration_script": "One stands. " + claim}
    assert script_edits.kept_claims(old, old, finding) == [claim]
    assert script_edits.kept_claims(old, {"narration_script": "One stands."}, finding) == []


def test_on_the_claude_engine_the_card_names_the_model_that_wrote_the_draft():
    models = {"writer": ["claude-x", "gemini-y"], "writer_named": ["claude-x", "gemini-y (billed)"],
              "asked_for_draft": "gemini-y (billed)"}
    assert origin_label("claude", models) == "claude-x and gemini-y (billed)"
    assert origin_label("claude", {"writer": ["claude-x"]}) == origin_label("claude") == "Claude"


# ------------------------------------------------------------------ rc97, second round: what a refused edit gets
@pytest.mark.parametrize("new, marked", [
    ("Nobody knows why the door was sealed", "Nobody knows why the door was sealed."),
    ("Why was the door sealed", "Why was the door sealed?"),
    ("The door fell. And how did they lift it", "The door fell. And how did they lift it?"),
    ("What was once a door is now a wall", None), ("Masons raised it in the", None),
    ("It stays shut!", "It stays shut!")])
@pytest.mark.parametrize("old", ["Who sealed the door?", "The door was sealed."])
def test_a_sentence_without_its_mark_takes_the_one_its_own_words_ask_for(old, new, marked):
    assert script_edits.marked(old, new) == marked


FACT = {"id": "f1", "statement": "The door was raised in 2560 BC.", "disputed": True, "evidence": [],
        "hedge": "By one estimate, the door was raised in 2560 BC."}
GOOD = "By one estimate, masons raised the door in 2560 BC."


def _asked(engine, monkeypatch, *replies):
    draft = _package(engine.payload, HOOK, BODY[0], RAISED, PAYOFF, CLOSE)
    engine._second_look_spent, engine._promise_broken = False, []
    monkeypatch.setattr(script_engine.fact_sheet, "as_prompt", lambda sheet: "facts")
    asked = []

    def ask(system, prompt, schema, **k):
        asked.append(prompt)
        reply = replies[min(len(asked), len(replies)) - 1]
        return Edits(edits=[Edit(target="narration_script", sentence=3, find="", replace=reply)])
    monkeypatch.setattr(script_engine, "_structured", ask)
    return asked, lambda: engine._revised(draft.model_dump(), "1 claim", {**SHEET, "facts": [FACT]})


@pytest.mark.parametrize("bad, why", [
    ("Masons raised the door in 2560 BC.", "states a disputed figure without its hedge"),
    ("By one estimate, masons raised it in the", "is not a whole sentence"),
    ("What was once a door is now a wall", "is not a whole sentence")])
def test_a_refused_edit_gets_the_one_second_look_with_the_reason(engine, monkeypatch, bad, why):
    asked, revise = _asked(engine, monkeypatch, bad, GOOD)
    assert GOOD in revise().narration_script
    assert len(asked) == 2 and why in asked[1] and why not in asked[0]


def test_a_refused_edit_is_never_asked_a_third_time(engine, monkeypatch):
    asked, revise = _asked(engine, monkeypatch, "Masons raised the door in 2560 BC.")
    assert revise() is None and len(asked) == 2
    assert revise() is None and len(asked) == 3          # the second look is spent: one call, no other
