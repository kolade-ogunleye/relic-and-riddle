"""rc90: a caption, length or opening edit never damages the narration it was asked to tidy.

Production, Borobudur, 2026-12-24: the draft said "about 27,000 square feet, or 2,500 square meters, of reliefs, where
surveys count either 2,670 or 2,672 carved stone panels". The captions had no legal form for "or 2,500 square meters,"
(one letter too wide for a line), so "or" ended the caption before it and the narrow edits were asked to rephrase. What
they returned was voiced: "about 27,000 square feet of reliefs, 2,500 square meters, and there surveys count ..."."""
import json
from pathlib import Path

import pytest

from src import caption_construct as cc
from src import script_engine as se
from src import unit_trace as ut
from src import video_composer as vc
from src.models import ScriptPackage

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ("The walls hold about 27,000 square feet, or 2,500 square meters, of reliefs, where surveys count either "
         "2,670 or 2,672 carved stone panels.")
DAMAGED = ("The walls hold about 27,000 square feet of reliefs, 2,500 square meters, and there surveys count either "
           "2,670 or 2,672 carved stone panels.")


def _bursts(text):
    return [" ".join(w["word"] for w in p) for p in vc.caption_phrases(se.nominal_caption_words(text))]


def _faults(text):
    """The bursts of `text` that end on a closed word, or part a figure from its unit."""
    words = se.nominal_caption_words(text)
    links, at, out = vc.unit_links([w["word"] for w in words]), 0, []
    for p in vc.caption_phrases(words)[:-1]:
        at += len(p)
        if at - 1 in links or vc.never_end_end(p[-1]["word"]) and not vc.layout_resolved_end(p[-1]["word"]):
            out.append(" ".join(w["word"] for w in p))
    return out


# ---------------------------------------------------------------- the captions have a natural break
def test_both_halves_of_the_measure_are_their_own_captions():
    bursts = _bursts(DRAFT)
    assert "or 2,500 square meters," in bursts and any(b.endswith("27,000 square feet,") for b in bursts), bursts
    assert se.caption_break_findings(DRAFT) == [] and se.caption_break_problems(DRAFT) == []
    _, forms, rec = cc.construct(se.nominal_caption_words(DRAFT))
    assert "or 2,500 / square meters," in [r["text"] for r in rec["measure_rows"]] and all(
        r["why"] for r in rec["measure_rows"])
    assert forms[("or", "2,500", "square", "meters,")][:2] == ("two", 2)


def test_a_measure_breaks_above_its_square_unit_or_under_its_hedge_only():
    assert vc.measure_row_legal("or 2,500 square meters,".split(), 2)
    assert vc.measure_row_legal("about 27,000 square feet".split(), 2)
    assert not vc.measure_row_legal("or 2,500 square meters,".split(), 3)          # square / meters
    assert not vc.measure_row_legal("2,500 square meters,".split(), 1)             # a figure alone on its row
    assert vc.measure_row_legal("or 12,500,000 kilometers,".split(), 2)            # the unit alone, the last of all
    assert not vc.measure_row_legal("or 2,500 square meters of".split(), 2)        # not the measure alone
    assert vc.measure_row_legal("or about 13 centimeters,".split(), 2)
    assert vc.measure_row_legal("hold approximately 280 feet,".split(), 2)
    assert vc.measure_row_legal("or more than two kilometers,".split(), 3)
    assert not vc.measure_row_legal("or more than two kilometers,".split(), 2)     # inside the hedge
    assert not vc.measure_row_legal("for over a thousand years".split(), 4)
    assert vc.measure_row_legal("approximately 280 feet,".split(), 1)
    assert vc.measure_row_legal("approximately 13 centimeters across".split(), 1)  # its dimension word with it
    assert not vc.measure_row_legal("approximately 13 centimeters across".split(), 2)   # at its hedge, not its unit
    assert not vc.measure_row_legal("or 280 feet,".split(), 1)                     # no hedge
    assert vc.measure_row_lone("approximately 280 feet,".split(), 1)
    assert not vc.measure_row_lone("or about 13 centimeters,".split(), 2)
    assert not vc.measure_row_legal("or about 13 carved panels".split(), 2)        # no measure
    assert cc.TIERS.index("glue") < cc.TIERS.index("measure_rows") < cc.TIERS.index("lone")


def test_the_measure_row_is_the_last_form_tried():
    """"or 85 meters," fits one line: it is never set on two rows."""
    text = "The room is about 280 feet, or 85 meters, below the surface."
    assert "or 85 meters," in _bursts(text)
    assert cc.construct(se.nominal_caption_words(text))[2]["measure_rows"] == []


FRAMES = ("The builders gave it {us}, or {metric}, of reliefs, where surveys count the panels.",
          "By one estimate, the chamber measures {us}, or {metric}, across. It still stands.")


def _spoken_metric(us, said):
    """The metric half as unit_trace.US_RULE has it said: the figure alone, a limit's words kept beside an "about"."""
    m = ut.measures(said)[0]
    bare = said[said.lower().index(said[len(m.bound_words):].strip().lower()):] if m.bound_words else said
    bare = bare.replace("-", " ").replace("metre", "meter")
    if bare.endswith("meter"):
        bare += "s"
    return f"{m.bound_words} {bare}" if m.bound in ("floor", "ceiling") and us.startswith("about ") else bare


def _ready_figures():
    return sorted({(r.us, _spoken_metric(r.us, r.said))
                   for path in sorted((ROOT / "data" / "fact_sheets").glob("*.json"))
                   for r in ut.us_figures(json.loads(path.read_text(encoding="utf-8"))) if r.us})


@pytest.mark.parametrize("us, metric", _ready_figures())
def test_every_ready_figure_said_in_both_units_has_a_natural_break(us, metric):
    for frame in FRAMES:
        assert _faults(frame.format(us=us, metric=metric)) == [], frame


# ---------------------------------------------------------------- an edit that damages the sentence is refused
@pytest.mark.parametrize("after, why", [
    (DAMAGED, "no word joining its figures"),
    (DRAFT.replace("feet, or 2,500", "feet, 2,500"), "no word joining its figures"),
    (DRAFT.replace(", or 2,500 square meters,", " and 2,500 square meters"), "no word joining its figures"),
    (DRAFT.replace("where surveys", "and there surveys"), "lost its relative word"),
    (DRAFT.replace("where surveys", "surveys"), "lost its relative word"),
    (DRAFT.replace("The walls", "The the walls"), "is doubled"),
    (DRAFT.replace("stone panels.", "stone panels and."), "stops short"),
])
def test_the_damage_an_edit_brings_is_named(after, why):
    said = se.edit_damage(DRAFT, after)
    assert said.startswith(se.EDIT_DAMAGE) and said.endswith(why), said


@pytest.mark.parametrize("after", [
    DRAFT, DRAFT.replace(", or 2,500 square meters,", ""),                        # one unit alone
    DRAFT.replace(", where surveys", ". Surveys"),                                # the clause its own sentence
    DRAFT.replace(", where surveys count either 2,670 or 2,672 carved stone panels", ""),
    "Of reliefs, the walls hold about 27,000 square feet, or 2,500 square meters.",
    "The walls hold 137 feet (41.75 m) and 138 feet (42 m) of reliefs.",          # a span, each end with its pair
])
def test_a_sound_edit_is_no_damage(after):
    assert se.edit_damage(DRAFT, after) == ""


# Sound edits the review found refused: a false refusal is worse than a miss (one shape per rule)
SOUND = [
    ("The walls, which rise 40 feet, still stand.", "The walls still stand. They rise 40 feet."),
    ("The king, who ruled for 12 years, built the tomb.", "The king built the tomb and ruled for 12 years."),
    ("The road, which crosses 12 rivers, is old.", "The road is old, and crosses 12 rivers."),
    ("It was the Nabataeans who carved the tombs.", "The Nabataeans, desert traders, carved the tombs."),
    ("Pilgrims, who came by sea, prayed here.", "Pilgrims sailed north, came by sea, and prayed here."),
    ("It is long.", "Within 40 miles, 12 temples stand."), ("It is long.", "Below 280 feet, 20,000 people could live."),
    ("It is long.", "It rises 481 feet, 2 feet above its neighbor."),
    ("It is long.", "The wall is 10 feet high and 3 meters thick."),
    ("It is long.", "It stands 30 feet tall, or 9 meters."),
    ("It is long.", "It stands 30 feet, about 9 meters, tall."),
    ("It is long.", "A 30-foot wall, 9 meters, rises here."), ("It is long.", "One, or, perhaps, two halls stood."),
    ("It is long.", "The masons knew that that wall would fall."), ("It is long.", "The town had had walls."),
    ("It is long.", "People of Pago Pago carved it."), ("It is long.", "Nobody knows what it is made of."),
    ("It is long.", "Either side holds 12 columns."), ("It is long.", "It weighs either 2.5 or 3 tons.")]


@pytest.mark.parametrize("before, after", SOUND)
def test_a_sound_rewording_is_let_through(before, after):
    assert se.edit_damage(before, after) == ""


@pytest.mark.parametrize("before, after", [
    ("The shaft is 280 feet, or 85 meters, deep.", "The shaft is 280 feet deep, 85 meters."),
    ("The dome, which spans 144 feet, has no steel.", "The dome, spans 144 feet, has no steel."),
    ("The city lies where two rivers meet.", "The city lies, two rivers meet."),
    ("Surveys count either 2,670 or 2,672 panels.", "Surveys count either 2,670, 2,672 panels."),
    ("It was sealed in 210 BC.", "It was was sealed in 210 BC."),
    ("It was sealed in 210 BC.", "It was sealed with an."),
    ("It was sealed in 210 BC.", "It was sealed in 210 210 BC.")])
def test_damage_that_cannot_be_read_as_sense_is_named(before, after):
    assert se.edit_damage(before, after).startswith(se.EDIT_DAMAGE)


def test_damage_the_draft_already_had_is_not_the_edits():
    assert se.edit_damage(DAMAGED, DAMAGED.replace("The walls", "Its walls")) == ""


def test_a_caption_edit_keeps_every_relative_word():
    """It regroups words; only an edit of the length may drop a clause."""
    before = "The masons who carved it left marks."
    assert se.edit_damage(before, "The masons carved it and left marks.") == ""
    assert "relative word" in se.edit_damage(before, "The masons carved it and left marks.", regrouped=True)


# ---------------------------------------------------------------- the edits that ask for it
def _pkg(curated_payload, narration):
    return ScriptPackage.model_validate(dict(curated_payload, narration_script=narration, emphasis_words=None,
                                             sentence_trace=None))


REST = " Why was it built? It still stands today."


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(se, "draft_problems", lambda pkg: [])
    monkeypatch.setattr(se.improve, "note", lambda *a, **k: None)
    monkeypatch.setattr(se.improve, "note_problems", lambda *a, **k: None)
    return se.ScriptEngine()


def _fit(monkeypatch, flagged):
    """caption_fit_problems by narration: `flagged` maps a text to how many of its sentences are flagged."""
    monkeypatch.setattr(se, "caption_fit_problems", lambda n, emphasis=None: [
        f"{se.CAPTION_FIT_PROBLEM}the captions of “{' '.join(se.caption_tokens(s))}” must break at “x”"
        for s in se._split_sentences(n)[:flagged[n]]])


@pytest.mark.parametrize("left, kept", [(2, False), (3, False), (1, True), (0, True)])
def test_a_caption_fit_edit_is_kept_only_when_fewer_sentences_are_flagged(monkeypatch, curated_payload, engine, left,
                                                                          kept):
    """Production kept one at "2 flagged sentence(s) before, 2 after"."""
    before = "The old stone temple rises here." + REST
    after = "Here the old stone temple rises." + REST
    _fit(monkeypatch, {before: 2, after: left})
    pkg = _pkg(curated_payload, before)
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: _pkg(curated_payload, after))
    out, _ = engine._fix_caption_fit(pkg, [], {"facts": []})
    assert out.narration_script == (after if kept else before)
    assert engine.last_caption_fit == {"before": 2, "asked": True, "kept": kept, "after": left if kept else 2}


def test_a_caption_fit_edit_that_damages_a_sentence_is_refused_even_so(monkeypatch, curated_payload, engine):
    before, after = DRAFT + REST, DRAFT.replace("where surveys", "there surveys") + REST
    _fit(monkeypatch, {before: 1, after: 0})
    pkg = _pkg(curated_payload, before)
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: _pkg(curated_payload, after))
    assert engine._fix_caption_fit(pkg, [], {"facts": []})[0] is pkg
    assert engine._caption_edits_ended(pkg)            # and no further caption edit of it is paid for


# ---------------------------------------------------------------- a refusal costs one rewrite at most, never the run
LONG = "Narration runs 60s when spoken; cut it to 90-100 words"
SHEET = {"sources": [], "facts": [
    {"id": "f1", "statement": "The walls hold reliefs.", "hedge": "", "disputed": False, "evidence": []}]}


@pytest.fixture
def loop(monkeypatch, curated_payload):
    """The real generate_script loop: the writer's drafts, the edit's answer and what each narration fails for are
    given; every paid call and ledger note is counted."""
    calls = {"writer": 0, "edit": 0, "notes": []}
    engine = se.ScriptEngine()

    def set_up(drafts, edit, fails, sheet=SHEET):
        def write(topic, feedback):
            calls["writer"] += 1
            return _pkg(curated_payload, drafts[min(calls["writer"], len(drafts)) - 1])

        def revise(*a):
            calls["edit"] += 1
            return _pkg(curated_payload, edit)
        monkeypatch.setattr(se, "draft_problems", lambda pkg: list(fails.get(pkg.narration_script, [])))
        monkeypatch.setattr(se, "caption_fit_problems", lambda *a, **k: [])
        monkeypatch.setattr(se, "_ready", lambda: True)
        monkeypatch.setattr("src.fact_evidence.require_signing_key", lambda: None)
        monkeypatch.setattr(se.improve, "note", lambda klass, detail, *a: calls["notes"].append((klass, detail)))
        monkeypatch.setattr(se.improve, "note_problems", lambda *a, **k: None)
        monkeypatch.setattr(engine, "_sheet", lambda topic: sheet)
        monkeypatch.setattr(engine, "_load_curated", lambda topic_id: None)
        monkeypatch.setattr(engine, "_generate_with_claude", write)
        monkeypatch.setattr(engine, "_revise_surgically", revise)
        monkeypatch.setattr(engine, "_with_graphics", lambda core, *a: core)
        return engine, calls
    return set_up


TOPIC = {"id": "t", "title": "T"}
BEFORE, AFTER = DRAFT + REST, DAMAGED + REST


def _named_on_the_card(payload):
    from src import trace_check
    note = trace_check.copy_check_note(payload, SHEET)
    return DAMAGED in note and "an automatic edit may have broken this sentence; read it aloud" in note


def test_an_edit_that_damages_every_time_costs_one_rewrite_and_is_delivered(loop):
    engine, calls = loop([BEFORE], AFTER, {BEFORE: [LONG]})
    out = engine.generate_script(TOPIC)
    assert out["narration_script"] == AFTER and calls["writer"] == 2 and calls["edit"] == 2
    assert out["edit_damage"] == [DAMAGED] and _named_on_the_card(out)
    assert [d.split(":")[0] for k, d in calls["notes"] if k == "script.edit_damage"] == [
        "Length edit refused", "Length edit kept"]


def test_the_rewrite_a_refusal_buys_is_used_when_it_passes(loop):
    clean = "The walls hold many carved reliefs." + REST
    engine, calls = loop([BEFORE, clean], AFTER, {BEFORE: [LONG]})
    out = engine.generate_script(TOPIC)
    assert out["narration_script"] == clean and calls["writer"] == 2 and "edit_damage" not in out


def test_when_the_later_drafts_fail_for_another_reason_the_refused_edit_is_delivered(loop):
    """Base would have delivered it on the first draft: a refusal never turns that into a failed run."""
    bad = "The aliens built it." + REST
    engine, calls = loop([BEFORE, bad, bad], AFTER, {BEFORE: [LONG], bad: ["Contains a trope."]})
    out = engine.generate_script(TOPIC)
    assert out["narration_script"] == AFTER and _named_on_the_card(out) and calls["writer"] == 3


def test_a_later_call_never_brings_back_an_older_drafts_refused_edit(loop):
    """The run's revision after a fact check: its failure is its own, and its budget is already spent."""
    clean, bad = "The walls hold many carved reliefs." + REST, "The aliens built it." + REST
    engine, calls = loop([BEFORE, clean, bad], AFTER, {BEFORE: [LONG], bad: ["Contains a trope."]})
    first = engine.generate_script(TOPIC)
    engine._revise_surgically = lambda *a: None
    with pytest.raises(se.ScriptUnavailableError):
        engine.generate_script(TOPIC, revision_notes="x", previous=first)


def test_the_last_attempt_never_refuses(loop):
    engine, calls = loop([BEFORE], AFTER, {BEFORE: [LONG]})
    out = engine.generate_script(TOPIC, max_attempts=1)
    assert out["narration_script"] == AFTER and calls["writer"] == 1 and out["edit_damage"] == [DAMAGED]


@pytest.mark.parametrize("repair", [False, True], ids=["fact revision", "repair of the last draft"])
def test_a_finished_fact_revision_is_never_thrown_away(loop, curated_payload, repair):
    """_settled: the revision runs long and its length edit damages a sentence; no draft is written again for it."""
    engine, calls = loop([], AFTER, {BEFORE: [LONG]})
    answers = [BEFORE, AFTER]     # the fact revision, then its length edit

    def revise(*a):
        calls["edit"] += 1
        return _pkg(curated_payload, answers[calls["edit"] - 1])
    engine._revise_surgically = revise
    previous = dict(_pkg(curated_payload, "It was false." + REST).model_dump(), fact_sheet=True)
    out = (engine.repair_blocked(TOPIC, previous, "'It was false' (narration; untraced: none)") if repair else
           engine.generate_script(TOPIC, revision_notes="x", previous=previous))
    assert out is not None and out["narration_script"] == AFTER and _named_on_the_card(out)
    assert calls["writer"] == 0 and calls["edit"] == 2


def test_an_off_sheet_name_still_blocks_whatever_the_edits_english(loop):
    off = se.OFF_SHEET_PROBLEM + "Atlantis"
    engine, calls = loop([BEFORE], AFTER, {BEFORE: [off], AFTER: [off]})
    with pytest.raises(se.ScriptUnavailableError):
        engine.generate_script(TOPIC)
    assert calls["writer"] == 3


def test_a_new_process_that_revises_another_sentence_keeps_the_cards_note(loop, curated_payload):
    import json
    e, _calls = loop([BEFORE], AFTER, {BEFORE: [LONG]})
    saved = json.loads(json.dumps(e.generate_script(TOPIC, max_attempts=1)))
    assert _named_on_the_card(saved)
    se._length_history["key"] = None   # a new process
    e2, _calls = loop([], None, {})
    for name in ("_damage_kept", "_damage_spent"):
        e2.__dict__.pop(name, None)
    other = AFTER.replace("It still stands today.", "It stands there today.")
    assert other != AFTER
    e2._revise_surgically = lambda *a: _pkg(curated_payload, other)
    out = e2.generate_script(TOPIC, revision_notes="x", previous=saved)
    assert out["narration_script"] == other and _named_on_the_card(out)


def test_the_card_names_it_only_while_the_narration_says_it():
    from src import trace_check
    payload = {"narration_script": "The walls were mended.", "edit_damage": [DAMAGED]}
    assert trace_check.copy_check_note(payload, SHEET) == ""


def test_a_refused_caption_edit_reaches_the_ledger(monkeypatch, curated_payload, engine):
    noted = []
    monkeypatch.setattr(se.improve, "note", lambda klass, detail, *a: noted.append((klass, detail)))
    _fit(monkeypatch, {BEFORE: 1, AFTER: 0})
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: _pkg(curated_payload, DRAFT.replace(
        "where surveys", "there surveys") + REST))
    engine._fix_caption_fit(_pkg(curated_payload, BEFORE), [], {"facts": []})
    assert [k for k, _ in noted] == ["script.edit_damage"] and noted[0][1].startswith("Caption edit refused: ")


def test_the_frozen_round_4_units_are_as_they_were():
    assert not vc._R4_MEASURE_UNITS & {"kilogram", "kilograms", "liter", "liters", "gallon", "gallons", "mph"}
    assert {"kilograms", "liters", "gallons", "mph"} <= vc.MEASURE_UNITS


def test_the_editor_is_told_once():
    assert se.REVISE_SYSTEM.count("EVERY EDITED SENTENCE is correct spoken English") == 1
