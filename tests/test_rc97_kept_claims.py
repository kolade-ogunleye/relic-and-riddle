"""rc97: a sound surgical revision was thrown away as one that "kept a rejected claim", 13 times in the development
logs, and each cost a new draft: the claim was found in the fix itself (inside its hedge), in an earlier draft's list,
or in a record that only followed the edit (closing_sentence, sentence_trace)."""
import pytest

from src import script_edits, script_engine
from src.script_engine import Edit, Edits, ScriptEngine
from tests.test_rc97_script_ladder import BODY, CLOSE, HOOK, PAYOFF, SHEET, _package

CLAIM = "The curse keeps this door sealed today."
FINDING = f"1 untraceable claim(s): '{CLAIM}' ([narration]; untraced: no fact says so)"


def _revise(monkeypatch, draft, findings, *edits):
    monkeypatch.setattr(script_engine, "_structured", lambda *a, **k: Edits(edits=[Edit(**e) for e in edits]))
    return ScriptEngine()._revise_surgically(draft, findings, SHEET)


@pytest.mark.parametrize("edit", [
    dict(target="narration_script", sentence=6, find="", replace=CLOSE),
    dict(target="narration_script", find=CLAIM, replace=CLOSE),
    dict(find=CLAIM, replace=CLOSE)])
def test_a_rejected_close_replaced_in_the_narration_is_gone_everywhere(monkeypatch, curated_payload, edit):
    said = [HOOK, *BODY, PAYOFF, CLAIM]
    draft = _package(curated_payload, *said, sentence_trace=[{"sentence": s, "fact_ids": ["f1"]} for s in said])
    out = _revise(monkeypatch, draft.model_dump(), FINDING, edit)
    assert out is not None and CLAIM not in out.model_dump_json()
    assert out.closing_sentence == CLOSE and out.narration_script.endswith(CLOSE)


def test_a_claim_the_revision_did_not_touch_is_still_kept(monkeypatch, curated_payload):
    draft = _package(curated_payload, HOOK, *BODY, PAYOFF, CLOSE, first_comment=CLAIM)
    assert _revise(monkeypatch, draft.model_dump(), FINDING,
                   dict(target="narration_script", sentence=2, find="", replace="Masons cut one block.")) is None


def test_a_claim_put_inside_its_hedge_is_the_fix(monkeypatch, curated_payload):
    claim = "Masons carved nine doors out of the granite."
    draft = _package(curated_payload, HOOK, claim, *BODY, PAYOFF, CLOSE)
    out = _revise(monkeypatch, draft.model_dump(), f"'{claim}' (narration; overstated: needs the hedge)",
                  dict(target="narration_script", sentence=2, find="", replace="By one estimate, m" + claim[1:]))
    assert "By one estimate, masons carved nine doors" in out.narration_script


def test_an_earlier_drafts_claim_counts_only_said_as_it_was():
    whole = "Surveys give the door as nine feet, though later ones say ten."
    findings = ("1 claim(s): 'Another sentence that was rejected here.' (caption; x)\n\nRejected in earlier drafts "
                "of this script. Do not restate: 'Surveys give the door as nine feet' (slide; overstated)")
    old = {"narration_script": whole}
    assert script_edits.kept_claims(old, old, findings) == []
    bare = {"narration_script": "Surveys give the door as nine feet."}
    assert script_edits.kept_claims(old, bare, findings) == ["Surveys give the door as nine feet"]
