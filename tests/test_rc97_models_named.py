"""rc97 S3: a run's failure, its card and the ledger name the models truly asked, on which key, and what each failed at
("gemini-free" stood in the failure of a run whose every call was billed: production, 2026-12-26)."""
import pytest

from src import free_llm, gemini, improve, llm, script_engine
from src.script_engine import ScriptUnavailableError, asked_note, models_note
from src.telegram_bot import origin_label
from tests.test_rc97_script_ladder import (BODY, CLOSE, HOOK, LABEL, PAYOFF, TOPIC, _claude, _package, _reviser,
                                           _writes)
from tests.test_rc97_script_ladder import engine as engine  # noqa: F401  the ladder's fixture


def _served(monkeypatch, engine, name, key):
    """The writer's draft answered by `name` on `key`, as free_llm records it."""
    write = engine._generate_with_claude

    def noted(topic, feedback, ask=None, **_k):
        if ask is None:
            llm.note_served(name, key)
        return write(topic, feedback, ask) if ask else write(topic, feedback)
    monkeypatch.setattr(engine, "_generate_with_claude", noted)


def test_the_note_counts_each_model_and_says_what_it_failed_at():
    assert asked_note([("gemini-x (billed)", "hook opens on a label"), ("gemini-x (billed)", "too long when spoken"),
                       ("claude-y", "too short when spoken")]) == (
        "gemini-x (billed) twice (hook opens on a label; too long when spoken), claude-y once (too short when spoken)")


def test_the_runs_failure_names_the_models_and_never_a_free_one_for_billed_calls(engine, monkeypatch):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad)
    _served(monkeypatch, engine, "gemini-x", "billed")
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, bad)
    with pytest.raises(ScriptUnavailableError) as raised:
        engine.generate_script(TOPIC)
    said = str(raised.value)
    assert "made 3 attempts" in said and "gemini-x (billed) twice (" in said and "claude-test once (" in said
    assert "free" not in said
    assert improve.classify_failure("ScriptUnavailableError: " + said) == "run.failed.script_unavailable"
    assert engine.last_draft_problems[0].startswith("draft 1 by gemini-x (billed): ")
    assert engine.last_draft_problems[2].startswith("draft 3 by claude-test: ")


def test_a_provider_not_asked_is_said_in_the_failure(engine, monkeypatch):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad)
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, bad, cap=0.0)
    with pytest.raises(ScriptUnavailableError, match="Not asked: Claude has no monthly cap set"):
        engine.generate_script(TOPIC)


def test_a_script_the_other_provider_wrote_is_recorded_and_labelled_so(engine, monkeypatch):
    bad, good = (_package(engine.payload, first, *BODY, PAYOFF, CLOSE) for first in (LABEL, HOOK))
    _writes(monkeypatch, engine, bad)
    _served(monkeypatch, engine, "gemini-x", "billed")
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, good)
    models = engine.generate_script(TOPIC)["llm_models"]
    assert models == {"writer": ["gemini-x", "claude-test"], "writer_named": ["gemini-x (billed)", "claude-test"],
                      "asked_for_draft": "claude-test"}
    assert origin_label("gemini-free", models) == "gemini-x (billed) and claude-test"
    assert "unavailable" not in models_note(models) and "asked for a draft" in models_note(models)
    assert "script.other_writer" in engine.notes


def test_a_draft_settled_by_code_says_so_on_the_card(engine, monkeypatch):
    full = [HOOK, *BODY, PAYOFF, CLOSE]
    engine.runs = lambda text: 53.4 if text == " ".join(full) else 47.0
    _writes(monkeypatch, engine, _package(engine.payload, *full))
    _reviser(monkeypatch, engine)
    note = engine.generate_script(TOPIC)["length_note"]
    assert any(s in note for s in BODY) and "once" not in note.split("times")[0]
    from src.review_card import NOTE_KEYS
    assert "length_note" in NOTE_KEYS


@pytest.mark.parametrize("named, label", [
    (["gemini-x (billed)"], "Gemini, billed key"), (["gemini-x (free tier)"], "Gemini, free tier"),
    (["gemini-x (free tier)", "gemini-x (billed)"], "Gemini, free tier and billed key")])
def test_the_card_names_the_key_the_calls_ran_on(named, label):
    assert origin_label("gemini-free", {"writer": ["gemini-x"], "writer_named": named}) == label


def test_a_free_call_that_moved_to_the_billed_key_is_named_billed(monkeypatch):
    monkeypatch.setattr(free_llm.config, "GEMINI_FREE_API_KEY", "free-key")
    monkeypatch.setattr(free_llm.config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(free_llm, "_free_slow_until", {})
    asked = []

    def structured(system, prompt, schema, key=None, **k):
        asked.append(key)
        if key == "free-key":
            raise gemini.QuotaExhausted("429")
        return "ok"
    monkeypatch.setattr(gemini, "structured", structured)
    monkeypatch.setattr(free_llm, "_paid_fallback",
                        lambda *a, **k: free_llm._ask("billed", "s", "p", str, key="billed-key"))
    with llm.watch_named() as outer:
        with llm.watch_named() as named:
            free_llm.structured("s", "p", str)
    assert asked == ["free-key", "billed-key"]
    assert named == outer == [f"{free_llm.config.FREE_WRITER_MODEL} (billed)"]


def test_the_writer_is_named_by_its_model_when_it_cannot_be_reached(monkeypatch):
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: True)
    monkeypatch.setattr(script_engine.config, "FREE_TIER_HEAVY", False)
    assert script_engine.writer_name() == f"{script_engine.config.FREE_WRITER_MODEL} (billed)"
