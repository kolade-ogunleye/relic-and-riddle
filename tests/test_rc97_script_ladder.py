"""rc97 S2: a script refused for its form is repaired where the fault is, then asked of another provider, and the best
draft ships when code can settle what is left. Production, 2026-12-26: three drafts of one model were each refused for
their form (the hook, the length by half a second, a missing full stop) and the episode was lost."""
import re

import pytest

from src import script_edits, script_engine
from src.llm import LLMError
from src.models import ScriptPackage
from src.script_engine import Edit, Edits, ScriptEngine, validate_structure

SHEET = {"topic_id": "t1", "facts": [],
         "sources": [{"title": "X", "url": "https://en.wikipedia.org/wiki/X", "tier": 2}]}
TOPIC = {"id": "t", "title": "T"}
HOOK, PAYOFF, CLOSE = "Why was the door sealed?", "The door kept a flooded shaft shut.", "Nobody has opened it since."
LABEL = "This door was a grave marker."
BODY = ["Masons cut the frame from one granite block.", "A bronze pin still holds the hinge.",
        "Red paint marks survive along the lintel."]


def _package(payload, *sentences, **update):
    said = " ".join(sentences)
    return ScriptPackage.model_validate(dict(payload, title="A Sealed Door", narration_script=said,
                                             caption="Granite, bronze and one flooded shaft.\n\n#stone #doors #craft",
                                             **{"hook_sentence": sentences[0], "payoff_sentence": sentences[-2],
                                                "closing_sentence": sentences[-1], "emphasis_words": None, **update}))


@pytest.fixture
def engine(monkeypatch, curated_payload):
    """The writer, the reviser's model and the other provider stubbed; every check real but the spoken length, which
    is `engine.runs` (narration -> seconds) read the way the real check says it, and the word-count bounds."""
    e = ScriptEngine()
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: True)
    monkeypatch.setattr(e, "_sheet", lambda topic: SHEET)
    monkeypatch.setattr(e, "_sheet_context", lambda sheet: ("notes", []))
    monkeypatch.setattr(e, "_with_graphics", lambda core, *a: core)
    monkeypatch.setattr(e, "_finalize", lambda pkg, topic, **k: dict(pkg.model_dump(), **k))
    monkeypatch.setattr(e, "_fix_caption_breaks", lambda pkg, problems, sheet: (pkg, problems))
    monkeypatch.setattr(e, "_fix_caption_fit", lambda pkg, problems, sheet: (pkg, problems))
    monkeypatch.setattr(script_engine, "WORD_COUNT_FLOOR", 5)
    for name in ("cover_fit_problems", "cover_problems", "story_problems", "hedge_problems", "headline_problems",
                 "drawn_figure_problems", "scale_fit_problems", "caption_break_problems", "off_sheet_problems"):
        monkeypatch.setattr(script_engine, name, lambda *a, **k: [])
    monkeypatch.setattr(script_engine.audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: e.runs(text))
    monkeypatch.setattr(script_engine, "_pace_window", lambda: e.paces)
    monkeypatch.setattr(script_engine, "fit_speed", lambda text, seconds=None: None)
    monkeypatch.setattr(script_engine, "record_word_pace", lambda *a, **k: None)
    monkeypatch.setattr(script_engine.improve, "note_problems", lambda *a, **k: None)
    e.notes = []
    monkeypatch.setattr(script_engine.improve, "note", lambda klass, *a: e.notes.append(klass))
    e.runs, e.paces, e.asked, e.edits, e.other = (lambda text: 45.0), (1.0, 1.0), [], [], []
    script_engine._near_misses_kept.clear()
    e.payload = curated_payload
    yield e
    script_engine._near_misses_kept.clear()


def _writes(monkeypatch, engine, *drafts):
    def write(topic, feedback, ask=None, **_k):
        engine.asked.append(("other" if ask else "writer", feedback))
        if ask:
            return ask("s", "p", None)
        draft = drafts[min(sum(who == "writer" for who, _ in engine.asked), len(drafts)) - 1]
        if isinstance(draft, Exception):
            raise draft
        return draft
    monkeypatch.setattr(engine, "_generate_with_claude", write)


def _reviser(monkeypatch, engine, *replies):
    """The surgical reviser's model: its replies in turn, the last one again; the prompts are kept."""
    def ask(system, prompt, schema, **k):
        engine.edits.append(prompt)
        reply = replies[min(len(engine.edits), len(replies)) - 1] if replies else Edits(edits=[])
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(script_engine, "_structured", ask)


def _claude(monkeypatch, engine, reply, spent=0.0, cap=20.0, on=True):
    monkeypatch.setattr(script_engine.config, "CLAUDE_FALLBACK", on)
    monkeypatch.setattr(script_engine.config, "CLAUDE_MONTHLY_BUDGET_USD", cap)
    monkeypatch.setattr(script_engine.llm, "claude_available", lambda: True)
    monkeypatch.setattr(script_engine.llm, "month_spent", lambda: spent)

    def ask(system, prompt, schema, **k):
        engine.other.append(prompt)
        if isinstance(reply, Exception):
            raise reply
        script_engine.llm.note_served("claude-test")
        return reply
    monkeypatch.setattr(script_engine, "structured_call", ask)


# ------------------------------------------------------------------ edits by position
def test_a_sentence_said_twice_or_quoted_loosely_is_edited_where_it_stands():
    said = f"{HOOK} {BODY[0]} {BODY[1]} {PAYOFF} {CLOSE}"
    assert script_edits.place_of(said, "The door kept the flooded shaft shut") == 3
    assert script_edits.place_of(said + " " + BODY[0], BODY[0]) == 5
    assert script_edits.place_of(said, "An unrelated remark about rivers.") is None


def test_the_reviser_edits_by_number_and_the_marked_sentences_follow(engine, monkeypatch):
    draft = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _reviser(monkeypatch, engine, Edits(edits=[
        Edit(target="narration_script", sentence=1, find="", replace=HOOK),
        Edit(find=LABEL, replace=HOOK),                       # the same edit again by text: already made
        Edit(target="payoff_sentence", find=PAYOFF, replace=PAYOFF),
        Edit(target="narration_script", sentence=6, find="", replace="Nobody has turned it since.")]))
    out = engine._revise_surgically(draft.model_dump(), "OPENING: x", SHEET)
    assert out.narration_script == " ".join([HOOK, *BODY, PAYOFF, "Nobody has turned it since."])
    assert (out.hook_sentence, out.closing_sentence) == (HOOK, "Nobody has turned it since.")
    assert "1. " + LABEL in engine.edits[0] and "6. " + CLOSE in engine.edits[0]


@pytest.mark.parametrize("edit", [
    dict(sentence=5, find="", replace="Its iron lock weighs nine pounds."),   # the payoff forgotten
    dict(sentence=5, find="", replace="Its iron lock weighs nine pounds. The door kept the flooded shaft shut."),
    dict(find="The door kept the flooded shaft shut", replace="Its iron lock weighs nine pounds. " + PAYOFF),
])
def test_an_extension_adds_before_the_payoff_and_never_loses_it(engine, monkeypatch, edit):
    draft = _package(engine.payload, HOOK, *BODY, PAYOFF, CLOSE)
    _reviser(monkeypatch, engine, Edits(edits=[Edit(target="narration_script", **edit)]))
    out = engine._revise_surgically(draft.model_dump(), "LENGTH: extend the narration to 99-105 words", SHEET)
    assert out.narration_script == " ".join([HOOK, *BODY, "Its iron lock weighs nine pounds.", PAYOFF, CLOSE])
    assert out.payoff_sentence == PAYOFF


def test_a_number_that_names_no_sentence_is_refused(engine, monkeypatch):
    draft = _package(engine.payload, HOOK, *BODY, PAYOFF, CLOSE)
    _reviser(monkeypatch, engine, Edits(edits=[Edit(target="narration_script", sentence=9, find="", replace="X.")]))
    assert engine._revise_surgically(draft.model_dump(), "LENGTH: x", SHEET) is None


# ------------------------------------------------------------------ the last sentence closed by code
@pytest.mark.parametrize("last, closing, expected", [
    ("Nobody has opened it since", "Nobody has opened it since", "Nobody has opened it since."),
    ("Nobody has opened it since…", "Nobody has opened it since", "Nobody has opened it since."),
    ("So why was the door sealed", "So why was the door sealed", "So why was the door sealed?"),
    ("Why was the door sealed", "Why was the door sealed", "Why was the door sealed?"),
    ("Nobody has opened", "Nobody has opened it since.", "Nobody has opened it since."),   # cut off
])
def test_an_open_last_sentence_is_closed(last, closing, expected):
    assert script_edits.closed(f"{HOOK} {PAYOFF} {last}", closing) == f"{HOOK} {PAYOFF} {expected}"


@pytest.mark.parametrize("last, closing", [
    ("Nobody has opened it since the", "Nobody has opened it since the"),       # needs another word
    ("Nobody has opened it and its", "Nobody has opened it and its"),
    ("Nobody has opened it —", "Nobody has opened it —"),
    ("Nobody has opened it since", "The shaft is still flooded."),              # not what the writer calls the close
    ("Nobody knows", "Nobody knows"),
])
def test_a_last_sentence_that_may_be_unfinished_is_left_to_its_writer(last, closing):
    said = f"{HOOK} {PAYOFF} {last}"
    assert script_edits.closed(said, closing) == said


def test_a_closing_quote_after_the_mark_ends_the_narration(engine):
    draft = _package(engine.payload, HOOK, *BODY, PAYOFF, "The mason wrote, “leave it shut.”")
    assert not [p for p in validate_structure(draft) if "terminal punctuation" in p]


# ------------------------------------------------------------------ the ladder
def test_the_lost_run_now_ships_its_first_draft_for_one_short_edit(engine, monkeypatch):
    """Draft 1 as production had it: a question hook and 0.6 s under the floor."""
    sentences = [HOOK, *BODY, PAYOFF, CLOSE]
    engine.runs = lambda text: 41.9 if text == " ".join(sentences) else 44.0
    _writes(monkeypatch, engine, _package(engine.payload, *sentences))
    _reviser(monkeypatch, engine, Edits(edits=[Edit(target="narration_script", sentence=5, find="",
                                                    replace="Its iron lock weighs nine pounds.")]))
    out = engine.generate_script(TOPIC)
    assert len(engine.asked) == 1 and len(engine.edits) == 1
    assert "Its iron lock weighs nine pounds. " + PAYOFF in out["narration_script"]


def test_the_third_draft_is_asked_of_the_other_provider_with_the_best_draft_and_its_faults(engine, monkeypatch):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    good = _package(engine.payload, HOOK, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad)
    _reviser(monkeypatch, engine)                                    # the short edits change nothing
    _claude(monkeypatch, engine, good)
    out = engine.generate_script(TOPIC)
    assert [who for who, _ in engine.asked] == ["writer", "writer", "other"] and out["hook_sentence"] == HOOK
    asked = engine.asked[-1][1]
    assert "<best_draft>" in asked and LABEL in asked and "opens on a label" in asked


@pytest.mark.parametrize("claude, why", [
    (dict(cap=0.0), "no monthly cap"), (dict(spent=20.0), "cap is spent"), (dict(on=False), "switched off")])
def test_a_provider_without_a_cap_or_at_it_is_skipped_and_said(engine, monkeypatch, claude, why):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad)
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, bad, **claude)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_script(TOPIC)
    assert engine.other == [] and [who for who, _ in engine.asked] == ["writer"] * 3
    assert any(why in p for p in engine.last_draft_problems)


def test_the_other_provider_is_asked_at_most_twice_in_a_run(engine, monkeypatch):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad)
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, bad)
    engine.length_run = "run"
    for _ in range(4):
        with pytest.raises(script_engine.ScriptUnavailableError):
            engine.generate_script(TOPIC, previous=None if not engine.asked else bad.model_dump(), revision_notes="")
    assert len(engine.other) == script_engine.OTHER_WRITER_ASKS


def test_a_writer_that_goes_out_hands_its_draft_to_the_other_provider(engine, monkeypatch):
    bad = _package(engine.payload, LABEL, *BODY, PAYOFF, CLOSE)
    _writes(monkeypatch, engine, bad, LLMError("timed out"))
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, _package(engine.payload, HOOK, *BODY, PAYOFF, CLOSE))
    assert engine.generate_script(TOPIC)["hook_sentence"] == HOOK
    assert [who for who, _ in engine.asked] == ["writer", "writer", "other"]


# ------------------------------------------------------------------ the best draft ships
def _spent(monkeypatch, engine, *sentences, **update):
    """Every writer returns this draft and no short edit helps."""
    _writes(monkeypatch, engine, _package(engine.payload, *sentences, **update))
    _reviser(monkeypatch, engine)
    _claude(monkeypatch, engine, LLMError("down"))


def test_a_draft_a_little_too_long_loses_one_whole_spare_sentence(engine, monkeypatch):
    full = [HOOK, *BODY, PAYOFF, CLOSE]
    engine.runs = lambda text: 53.4 - 1.2 * (len(full) - len(script_edits.sentences(text))) * 5
    _spent(monkeypatch, engine, *full)
    out = engine.generate_script(TOPIC)
    kept = script_edits.sentences(out["narration_script"])
    assert len(kept) == len(full) - 1 and set(kept) < set(full)
    assert kept[0] == HOOK and kept[-2:] == [PAYOFF, CLOSE] and "script.shipped_minor" in engine.notes


def test_a_draft_without_its_last_mark_a_second_over_is_closed_and_kept(engine, monkeypatch):
    """Draft 3 of the lost run: no closing mark, a second over the plan, a question for a hook."""
    engine.runs = lambda text: 52.6
    _spent(monkeypatch, engine, HOOK, *BODY, PAYOFF, CLOSE.rstrip("."))
    out = engine.generate_script(TOPIC)
    assert out["narration_script"] == " ".join([HOOK, *BODY, PAYOFF, CLOSE]) and out["closing_sentence"] == CLOSE
    assert len(engine.asked) == 1 and 1 <= len(engine.edits) <= 2     # its trim attempts, then kept as it is


def test_a_draft_two_seconds_and_more_over_does_not_ship(engine, monkeypatch):
    engine.runs = lambda text: 53.6
    _spent(monkeypatch, engine, HOOK, *BODY, PAYOFF, CLOSE)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_script(TOPIC)


def test_a_draft_just_under_the_floor_ships_when_its_usual_take_reaches_it(engine, monkeypatch):
    engine.runs, engine.paces = (lambda text: 43.0), (0.975, 1.05)      # 41.9 s at the fastest take, 43.5 s as usual
    _spent(monkeypatch, engine, HOOK, *BODY, PAYOFF, CLOSE)
    assert engine.generate_script(TOPIC)["payoff_sentence"] == PAYOFF


def test_a_draft_whose_usual_take_is_short_does_not_ship(engine, monkeypatch):
    engine.runs, engine.paces = (lambda text: 41.0), (0.98, 1.02)
    _spent(monkeypatch, engine, HOOK, *BODY, PAYOFF, CLOSE)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_script(TOPIC)


def test_a_draft_with_another_blocking_fault_never_ships(engine, monkeypatch):
    engine.runs = lambda text: 52.6
    _spent(monkeypatch, engine, LABEL, *BODY, PAYOFF, CLOSE)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_script(TOPIC)


@pytest.mark.parametrize("sentences, shown, spare", [
    ([HOOK, *BODY, PAYOFF, CLOSE], "", [2, 3]),
    ([HOOK, "A bronze pin holds the hinge.", "It never rusted.", PAYOFF, CLOSE], "", []),         # each leans on one
    ([HOOK, BODY[0], "The slab weighs 40 tons.", BODY[1], PAYOFF, CLOSE], "40 TONS", [3]),        # the cover's figure
    ([HOOK, BODY[0], "Rain filled the shaft.", BODY[1], PAYOFF, CLOSE], "", [3]),                 # the payoff's word
    ([HOOK, "Miners cut it in 210 B.C.", "Red paint survives.", BODY[1], PAYOFF, CLOSE], "", [3]),   # perhaps one half
    ([HOOK, PAYOFF, CLOSE], "", []),
])
def test_only_a_sentence_nothing_leans_on_is_spare(sentences, shown, spare):
    assert script_edits.spare_sentences(" ".join(sentences), shown) == spare


def test_every_shipped_change_is_whole_sentences(engine):
    said = f"{HOOK} {' '.join(BODY)} {PAYOFF} {CLOSE}"
    for i in script_edits.spare_sentences(said, ""):
        left = script_edits.replaced_at(said, {i: ""})
        assert set(script_edits.sentences(left)) < set(script_edits.sentences(said))
        assert re.search(r"[.?]$", left)
