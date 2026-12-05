"""FX-TYPE2 (Fable pre-read 2026-12-04, lander rulings for the stream): S1 the captions' fit checked at authoring;
S3 the stat slide's figure; S11 the small type items. No test calls an API: the writer is stubbed."""
import pytest

from src import script_engine
from src.models import ScriptPackage
from src.script_engine import CAPTION_FIT_PROBLEM, ScriptEngine, caption_fit_problems

# real board copy (amber_room_heist 1792790550, voynich_manuscript 1792965308: the caption fixtures' narrations)
LONE_ROW = ("Documentation tracking its location ends in August 1944, when Allied bombers heavily fire-bombed "
            "Königsberg.")
NAME_SPLIT = ("Investigations conclude the room was most likely incinerated when Königsberg Castle was bombed by "
              "British aircraft and shelled by Soviet artillery.")
CLEAN = "The manuscript is named after Polish book dealer Wilfrid Voynich, who acquired it in 1912."


@pytest.mark.caption_fit_checked
def test_s1_a_sentence_set_only_with_a_one_word_row_is_named_at_authoring():
    problems = caption_fit_problems(LONE_ROW)
    assert len(problems) == 1 and problems[0].startswith(CAPTION_FIT_PROBLEM)
    assert "“Documentation / tracking” (a row of one word)" in problems[0]


@pytest.mark.caption_fit_checked
def test_s1_a_name_split_across_rows_is_named_and_a_clean_sentence_is_not():
    problems = caption_fit_problems(NAME_SPLIT, ["Königsberg Castle"])
    assert len(problems) == 1 and "“when Königsberg / Castle was bombed” (a name split across two rows)" in problems[0]
    assert caption_fit_problems(CLEAN, ["Wilfrid Voynich"]) == []


@pytest.mark.caption_fit_checked
def test_s1_a_closed_word_burst_end_is_named():
    # tunguska_event_1908 1792930600's sentence as the board's caption fixture sets it ("TIME, NEAR |")
    words = __import__("json").loads(open(
        "docs/reviews/freeze-panel-2026-11-04/fixtures/runs/run_tunguska_event_1908_1792930600/words.json",
        encoding="utf-8").read())
    narration = " ".join(w["word"] for w in words)
    found = script_engine.caption_fit_findings(narration, ["Podkamennaya Tunguska River", "meteor air burst"])
    assert {"kind": "closed_end", "shown": "time, near | the Podkamennaya Tunguska"} in [
        {k: f[k] for k in ("kind", "shown")} for f in found]


def _draft(curated_payload, narration):
    return ScriptPackage.model_validate(dict(curated_payload, narration_script=narration))


def _engine(monkeypatch, curated_payload, flagged):
    """The writer's loop with every other check passing; `flagged`: the narrations the caption-fit check names."""
    engine = ScriptEngine()
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(engine, "_sheet", lambda topic: None)
    monkeypatch.setattr(engine, "_finalize", lambda pkg, topic, **k: {"narration_script": pkg.narration_script, **k})
    monkeypatch.setattr(engine, "_narrow_edits", lambda pkg, problems, sheet: (pkg, problems))
    monkeypatch.setattr(script_engine.improve, "note_problems", lambda problems, source: None)
    monkeypatch.setattr(script_engine, "draft_problems",
                        lambda pkg: ["Narration is 3 words; must be 100"] if "FAILS" in pkg.narration_script else [])
    monkeypatch.setattr(script_engine, "caption_fit_problems", lambda narration, emphasis=None: [
        f"{CAPTION_FIT_PROBLEM}the on-screen captions of “{s}” ..." for s in flagged.get(narration, [])])
    return engine


def test_s1_a_passing_draft_with_a_caption_fault_goes_back_once_and_the_clean_rewrite_ships(monkeypatch,
                                                                                            curated_payload):
    drafts, feedbacks = ["A one. A two.", "B clean."], []
    engine = _engine(monkeypatch, curated_payload, {"A one. A two.": ["A one."]})
    monkeypatch.setattr(engine, "_generate_with_claude",
                        lambda topic, feedback: feedbacks.append(feedback) or _draft(curated_payload, drafts.pop(0)))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert out["narration_script"] == "B clean." and len(feedbacks) == 2
    assert CAPTION_FIT_PROBLEM in feedbacks[1] and "<previous_narration>\nA one. A two.\n" in feedbacks[1]
    assert engine.last_draft_problems == ["draft 1: caption fit (1 sentence(s))"]


def test_s1_a_rewrite_that_fails_its_checks_never_costs_the_passing_draft(monkeypatch, curated_payload):
    drafts = ["A one. A two.", "FAILS b.", "FAILS c."]
    engine = _engine(monkeypatch, curated_payload, {"A one. A two.": ["A one."]})
    monkeypatch.setattr(engine, "_generate_with_claude", lambda topic, feedback: _draft(curated_payload, drafts.pop(0)))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert out["narration_script"] == "A one. A two." and not drafts and out["origin"] != "curated"


def test_s1_no_extra_draft_the_last_one_ships_with_the_fewest_flagged_sentences(monkeypatch, curated_payload):
    drafts, calls = ["A.", "B.", "C."], []
    flagged = {"A.": ["1", "2"], "B.": ["1"], "C.": ["1", "2", "3"]}
    engine = _engine(monkeypatch, curated_payload, flagged)
    monkeypatch.setattr(engine, "_generate_with_claude",
                        lambda topic, feedback: calls.append(1) or _draft(curated_payload, drafts.pop(0)))
    out = engine.generate_script({"id": "t1", "title": "T"}, max_attempts=3)
    assert len(calls) == 3 and out["narration_script"] == "B."
