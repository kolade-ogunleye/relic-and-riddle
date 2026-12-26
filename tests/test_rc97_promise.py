"""rc97: a cover said a treasure was burned and buried, and the narration, shortened and then corrected, never said
burned (production, 2026-12-26). An edit may not take out the last sentence that keeps the headline's promise."""
import pytest

from src import script_edits, script_engine
from src.llm import LLMError
from src.script_engine import Edit, Edits, promise_fields, without_blocked_sentences
from tests.test_rc97_script_ladder import SHEET, _package
from tests.test_rc97_script_ladder import engine as engine  # noqa: F401  the ladder's fixture

HOOK, PAYOFF, CLOSE = "Why hide a treasure underground?", "The treasure lay in two pits.", "Nobody left a reason."
BURNED, FIXED = "Every bronze was burned in one night.", "The bronzes were burned before burial."
BODY = ["Farmers found the site by chance.", "Gold foil covered several masks."]
COVER = {"eyebrow": "ANCIENT RIDDLE", "line1": "BURNED AND BURIED", "line2": "GOLDEN MASKS", "tagline": "WHY?"}
FINDING = f"1 untraceable claim(s): '{BURNED}' ([narration]; overstated: no fact gives one night)"


def _draft(engine):
    return _package(engine.payload, HOOK, BODY[0], BURNED, BODY[1], PAYOFF, CLOSE,
                    thumbnail=COVER).model_copy(update={"title": "Burned and Buried"})


def _model(monkeypatch, *replies):
    asked = []

    def ask(system, prompt, schema, **k):
        asked.append(prompt)
        reply = replies[min(len(asked), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return Edits(edits=[Edit(target="narration_script", find="", **e) if "sentence" in e else Edit(**e)
                            for e in reply])
    monkeypatch.setattr(script_engine, "_structured", ask)
    return asked


@pytest.fixture
def fresh(engine):
    engine._second_look_spent, engine._promise_broken = False, []
    return engine


DROP, KEEP = [dict(sentence=3, replace="")], [dict(sentence=3, replace=FIXED)]


@pytest.mark.parametrize("findings", [FINDING, "LENGTH: rewrite the narration in 20-24 words"])
def test_an_edit_that_drops_the_promise_is_asked_once_more_and_corrects_it_in_place(fresh, monkeypatch, findings):
    asked = _model(monkeypatch, DROP, KEEP)
    out = fresh._revised(_draft(fresh).model_dump(), findings, SHEET)
    assert FIXED in out.narration_script and len(asked) == 2 and fresh._promise_broken == []
    assert "sentence 3: burned" in asked[0] and "no longer says “burned”" in asked[1]


def test_an_edit_that_keeps_it_costs_no_second_call(fresh, monkeypatch):
    asked = _model(monkeypatch, KEEP)
    assert FIXED in fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET).narration_script and len(asked) == 1


def test_a_headline_that_stops_promising_it_is_kept_too(fresh, monkeypatch):
    reply = DROP + [dict(find="Burned and Buried", replace="Buried in Two Pits"),
                    dict(find="BURNED AND BURIED", replace="BURIED IN TWO PITS")]
    asked = _model(monkeypatch, reply)
    out = fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET)
    assert out.title == "Buried in Two Pits" and len(asked) == 1 and fresh._promise_broken == []


@pytest.mark.parametrize("second", [DROP, LLMError("down")])
def test_a_second_miss_never_costs_the_script_and_is_said_on_the_card(fresh, monkeypatch, second):
    asked = _model(monkeypatch, DROP, second, DROP)
    out = fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET)
    assert out is not None and BURNED not in out.narration_script and len(asked) == 2
    fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET)
    assert len(asked) == 3                                              # the one more call is spent
    fields = promise_fields(out.model_dump(), fresh._promise_broken)
    assert fields["promise_broken"] == ["burned"] and "“burned”" in fields["promise_note"]
    from src.review_card import NOTE_KEYS
    assert "promise_note" in NOTE_KEYS


def test_a_second_edit_that_brings_a_new_fault_is_not_used(fresh, monkeypatch):
    long = FIXED + " " + " ".join(f"Mask {i} is gold." for i in range(9))
    fresh.runs = lambda text: 60.0 if "Mask 8" in text else 45.0
    _model(monkeypatch, DROP, [dict(sentence=3, replace=long)])
    out = fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET)
    assert "Mask 8" not in out.narration_script and fresh._promise_broken == ["burned"]


def test_a_claim_left_standing_is_asked_once_more_before_a_new_draft(fresh, monkeypatch):
    asked = _model(monkeypatch, [dict(sentence=2, replace="Farmers found it by chance.")], KEEP)
    out = fresh._revised(_draft(fresh).model_dump(), FINDING, SHEET)
    assert FIXED in out.narration_script and len(asked) == 2 and "still stands: “" + BURNED in asked[1]


def test_the_scripts_record_drops_the_note_once_the_word_is_back(fresh):
    draft = _draft(fresh).model_dump()
    assert promise_fields(draft, ["burned"]) == {}                      # said again
    assert promise_fields({**draft, "narration_script": HOOK}, []) == {}   # never said: another way of putting it


def test_a_blocked_sentence_taken_out_says_what_the_headline_lost(engine):
    payload = _draft(engine).model_dump()
    out = without_blocked_sentences(payload, FINDING)
    assert out["promise_broken"] == ["burned"] and "promise_note" in out


def test_code_never_drops_a_sentence_that_keeps_the_promise(engine):
    draft = _draft(engine).model_dump()
    said = draft["narration_script"]
    held = script_edits.carriers(draft)
    assert held[2] == ["burned"] and 2 in script_edits.spare_sentences(said, "")
    assert 2 not in script_edits.spare_sentences(said, "", held)


@pytest.mark.parametrize("before, after", [
    ("They burned it.", "Burning it took a day."), ("It was buried.", "The burial was quick.")])
def test_another_form_of_the_word_keeps_the_promise(before, after):
    copy = {"title": "Burned and Buried"}
    assert script_edits.broken_promises({"narration_script": before}, {**copy, "narration_script": after}) == []
