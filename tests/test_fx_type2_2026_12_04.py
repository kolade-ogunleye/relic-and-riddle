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


# ---------------------------------------------------------------------------------------------------------- S3
def test_s3_one_figure_size_over_both_copies_the_deeper_tier():
    from types import SimpleNamespace

    from src.multi_format import figure_set_floors

    def lay(stat, figure):
        return SimpleNamespace(meta={"stat": stat, "stack_tiers": {"figure": figure, "heading": 0, "body": 0}})
    ig = {1: (None, lay("ESTIMATED 144 FT", 4)), 3: (None, lay("94–104 MILLION YEARS AGO", 1)),
          5: (None, SimpleNamespace(meta={"stack_tiers": {"figure": 0}}))}   # no figure drawn: not a stat slide
    fb = {1: (None, lay("ESTIMATED 144 FT", 2)), 3: (None, lay("94–104 MILLION YEARS AGO", 1)),
          5: (None, SimpleNamespace(meta={"stack_tiers": {"figure": 2}}))}
    assert figure_set_floors(ig, fb) == {1: 4}


def test_s3_a_figure_floor_keeps_the_stack_off_every_larger_figure_tier(monkeypatch):
    from PIL import Image

    from src import multi_format as mf
    gen = mf.MultiFormatGenerator()
    seen = []
    real = gen._rows

    def rows(*a, **k):
        if k.get("tiers") is not None:
            seen.append(k["tiers"]["figure"])
        return real(*a, **k)
    monkeypatch.setattr(gen, "_rows", rows)
    im = Image.new("RGB", (1440, 1800))
    gen._slide_text(im, None, 1440, 1800, "MASSIVE SCALE",
                    "By one estimate, the central dome has an external diameter of 144 feet (44 m).",
                    stat="ESTIMATED 144 FT", full=False, b_lines=3, h_spec=(84, 52),
                    referent="EXTERNAL DIAMETER", figure_floor=3)
    assert seen and min(seen) >= 3


def _unit_rows(stat, referent="", figure=0):
    from PIL import Image, ImageDraw

    from src import multi_format as mf
    gen = mf.MultiFormatGenerator()
    px = gen._px(1440)
    d = ImageDraw.Draw(Image.new("RGB", (1440, 1800)))
    rows, _ = gen._rows(d, px, "ANCIENT COOLING", "", 1440 - 2 * px(gen.MARGIN), stat=stat, h_spec=(84, 52),
                        referent=referent, tiers={"heading": 0, "figure": figure, "body": 0})
    return [r for r in rows if r["name"] == "stat" and r.get("part") in ("unit", "tail")]


def test_s3_the_unit_is_one_colour_its_dimension_word_with_it():
    from src import brand
    from src.multi_format import figure_colour
    unit = _unit_rows("94–104 MILLION YEARS AGO")
    assert " ".join(r["text"] for r in unit).split() == ["MILLION", "YEARS", "AGO"]
    assert {r["fill"] for r in unit} == {figure_colour()} and brand.BONE not in {r["fill"] for r in unit}


def test_s3_a_two_word_referent_is_always_its_own_bone_lockup_never_inline():
    from src import brand
    rows = _unit_rows("ESTIMATED 144 FT", referent="EXTERNAL DIAMETER", figure=4)   # the IG copy's tier: inline fit
    tail = [r for r in rows if r["part"] == "tail"]
    assert [r["text"] for r in tail] == ["EXTERNAL", "DIAMETER"] and {r["fill"] for r in tail} == {brand.BONE}
    assert len({r["y"] for r in tail}) == 2


# ---------------------------------------------------------------------------------------------------------- S11
MYTH = "The Richat Structure is an impact crater"
FACT = "Impact theory disproved when suspected coesite was identified in 1969 as barite"


def test_s11_the_wide_myth_keeps_a_proper_name_on_one_row_when_a_smaller_share_allows():
    from src import design_cards as dc
    fit, _ = dc.myth_set(MYTH.upper(), FACT.upper(), "WIKIPEDIA.ORG", dc._Geo(1920, 1080), dc.myth_names(MYTH))
    assert fit[1] == ["THE RICHAT STRUCTURE", "IS AN IMPACT CRATER"] and fit[5] >= dc.MYTH_WIDE_MYTH_FLOOR


def test_s11_copy_with_no_name_sets_as_before():
    from src import design_cards as dc
    assert dc.myth_names(MYTH.upper()) == frozenset()   # capitals name nothing (line_policy.name_bonds)
    fit, _ = dc.myth_set(MYTH.upper(), FACT.upper(), "WIKIPEDIA.ORG", dc._Geo(1920, 1080))
    assert fit[1] == ["THE RICHAT", "STRUCTURE IS", "AN IMPACT CRATER"]


def test_s11_no_cover_style_draws_the_retired_hairline_rule():
    from PIL import Image

    from src import still_layout
    from src.visual_engine import VisualEngine
    copy = {"eyebrow": "DESERT ANOMALY", "line1": "SAHARA", "line2": "EYE", "tagline": "CARVED BY NATURE"}
    lay = still_layout.Layout("cover", (1080, 1920), (0, 0, 1080, 1920))
    im = VisualEngine.__new__(VisualEngine)._cover_lower_third(Image.new("RGB", (1080, 1920), (90, 70, 50)), copy,
                                                               lay=lay)
    assert im.size == (1080, 1920) and "rule" not in [e["name"] for e in lay.elements]
