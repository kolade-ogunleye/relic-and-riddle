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


@pytest.mark.parametrize("asked", ["repeat", "opening", "length"])
def test_the_other_short_edits_are_held_to_it_too(monkeypatch, curated_payload, engine, asked):
    pkg, damaged = _pkg(curated_payload, DRAFT + REST), _pkg(curated_payload, DAMAGED + REST)
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: damaged)
    monkeypatch.setattr(engine, "_sheet", lambda topic: {"facts": []})
    if asked == "repeat":
        got = engine._fix_by_edit(pkg, [se.REPEAT_PROBLEM + "x"], {"facts": []})
    elif asked == "opening":
        got = engine._edit_story(pkg, [se.STORY_PROBLEM + "x"], {"facts": []})
    else:
        got = engine._fit_length_by_editing(pkg, ["Narration runs 60s when spoken"], {"id": "t"}, "")
    assert got is None


def test_the_editor_is_told_once():
    assert se.REVISE_SYSTEM.count("EVERY EDITED SENTENCE is correct spoken English") == 1
