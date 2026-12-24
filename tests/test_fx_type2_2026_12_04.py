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
def test_s1_a_closed_word_burst_end_is_not_flagged():
    # tunguska_event_1908 1792930600 as the board's caption fixture sets it: "TIME, NEAR |" is a closed-word burst
    # end (lander round 2: not an 8.0 anchor, not flagged); its one-word rows and the name across rows are
    words = __import__("json").loads(open(
        "docs/reviews/freeze-panel-2026-11-04/fixtures/runs/run_tunguska_event_1908_1792930600/words.json",
        encoding="utf-8").read())
    narration = " ".join(w["word"] for w in words)
    found = script_engine.caption_fit_findings(narration, ["Podkamennaya Tunguska River", "meteor air burst"])
    assert {f["kind"] for f in found} == {"lone_row", "name_rows"}
    assert not any("near |" in f["shown"] for f in found)


def _draft(curated_payload, narration):
    return ScriptPackage.model_validate(dict(curated_payload, narration_script=narration))


def _engine(monkeypatch, curated_payload, flagged, writes):
    """The writer's loop with every other check passing; `flagged`: the sentences the caption-fit check names per
    narration; `writes`: the narrations the writer returns, in order."""
    engine = ScriptEngine()
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(engine, "_sheet", lambda topic: {"facts": []})
    monkeypatch.setattr(engine, "_finalize", lambda pkg, topic, **k: {"narration_script": pkg.narration_script, **k})
    monkeypatch.setattr(engine, "_narrow_edits", lambda pkg, problems, sheet: (pkg, problems))
    monkeypatch.setattr(script_engine.improve, "note_problems", lambda problems, source: None)
    monkeypatch.setattr(script_engine, "draft_problems", lambda pkg: [])
    monkeypatch.setattr(script_engine, "caption_fit_problems", lambda narration, emphasis=None: [
        f"{CAPTION_FIT_PROBLEM}the captions of “{s}” must break at ..." for s in flagged.get(narration, [])])
    calls = {"writer": 0}

    def write(topic, feedback):
        calls["writer"] += 1
        return _draft(curated_payload, writes.pop(0))
    monkeypatch.setattr(engine, "_generate_with_claude", write)
    return engine, calls


def test_s1_a_passed_draft_gets_one_targeted_edit_kept_when_it_flags_fewer(monkeypatch, curated_payload):
    flagged = {"Alpha beta gamma. Delta epsilon zeta.": ["Alpha beta gamma."],
               "Alfa beta gamma. Delta epsilon zeta.": []}
    engine, calls = _engine(monkeypatch, curated_payload, flagged, ["Alpha beta gamma. Delta epsilon zeta."])
    asked = []
    monkeypatch.setattr(engine, "_revise_surgically", lambda previous, findings, sheet: asked.append(findings) or
                        _draft(curated_payload, "Alfa beta gamma. Delta epsilon zeta."))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls["writer"] == 1 and len(asked) == 1 and asked[0].startswith("CAPTION: " + CAPTION_FIT_PROBLEM)
    assert out["narration_script"] == "Alfa beta gamma. Delta epsilon zeta."
    assert out["caption_fit"] == {"before": 1, "asked": True, "kept": True, "after": 0}


def test_s1_an_edit_that_leaves_as_many_flagged_is_not_kept(monkeypatch, curated_payload):
    """rc90: production kept one at "2 before, 2 after" that had only damaged its sentence."""
    draft, edit = "Alpha beta gamma. Delta epsilon zeta.", "Alfa beta gamma. Delta epsilon zeta."
    engine, calls = _engine(monkeypatch, curated_payload, {draft: ["Alpha beta gamma."], edit: ["Alfa beta gamma."]},
                            [draft])
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: _draft(curated_payload, edit))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls["writer"] == 1 and out["narration_script"] == draft
    assert out["caption_fit"] == {"before": 1, "asked": True, "kept": False, "after": 1}


@pytest.mark.parametrize("edit", ["Alpha beta gamma. Delta EPSILON zeta.", "Alpha beta gamma.", None, "raise"])
def test_s1_an_edit_that_breaks_a_guard_or_fails_never_costs_the_passed_draft(monkeypatch, curated_payload, edit):
    draft = "Alpha beta gamma. Delta epsilon zeta."
    engine, calls = _engine(monkeypatch, curated_payload, {draft: ["Alpha beta gamma."]}, [draft])

    def revise(previous, findings, sheet):
        if edit == "raise":
            raise script_engine.LLMError("down")
        return None if edit is None else _draft(curated_payload, edit)
    monkeypatch.setattr(engine, "_revise_surgically", revise)
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls["writer"] == 1 and out["narration_script"] == "Alpha beta gamma. Delta epsilon zeta."
    assert out["caption_fit"]["kept"] is False and out["caption_fit"]["before"] == 1


def test_s1_a_clean_draft_asks_no_edit(monkeypatch, curated_payload):
    engine, calls = _engine(monkeypatch, curated_payload, {}, ["Alpha beta gamma. Delta epsilon zeta."])
    monkeypatch.setattr(engine, "_revise_surgically", lambda *a: pytest.fail("no edit for a clean draft"))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls["writer"] == 1 and out["caption_fit"] == {"before": 0, "asked": False, "kept": False, "after": 0}


@pytest.mark.parametrize("before_break, kept", [(False, False), (True, True)])
def test_s1_the_fit_edit_never_brings_a_fresh_caption_break(monkeypatch, curated_payload, before_break, kept):
    """Lander round 3 (review should-fix 1, QF-150's "fresh" check): the fit edit is refused when the edited sentence
    carries a caption never-end break it did not carry before (a never-end break ranks above a one-word row); a break
    the sentence already had does not refuse it."""
    draft, edit = "Alpha beta gamma. Delta epsilon zeta.", "Alfa beta gamma. Delta epsilon zeta."
    engine, calls = _engine(monkeypatch, curated_payload, {draft: ["Alpha beta gamma."]}, [draft])

    def problems(pkg):
        broken = {"Alfa beta gamma."} | ({"Alpha beta gamma."} if before_break else set())
        return [f"{script_engine.CAPTION_BREAK_PROBLEM}the captions of “{s}” must break at ..."
                for s in script_engine._split_sentences(pkg.narration_script) if s in broken]
    monkeypatch.setattr(script_engine, "draft_problems", problems)
    monkeypatch.setattr(engine, "_revise_surgically", lambda previous, findings, sheet: _draft(curated_payload, edit))
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls["writer"] == 1 and out["caption_fit"]["kept"] is kept
    assert out["narration_script"] == (edit if kept else draft)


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


def test_s3_the_deck_path_draws_both_copies_again_on_the_floor_and_keeps_it_for_the_other_copy():
    from types import SimpleNamespace

    from src import multi_format as mf

    def deck(fb):   # a stat slide 1 whose copies set different tiers unless a floor holds them (slide 0 has none)
        floor = (mf._render_state.figure_floors or {}).get(1)
        tier = max(floor or 0, 4 if not fb else 2)
        return {0: (None, SimpleNamespace(meta={"stack_tiers": {"figure": 0}})),
                1: (None, SimpleNamespace(meta={"stat": "ESTIMATED 144 FT", "stack_tiers": {"figure": tier}}))}
    draws = []

    def draw_both():
        draws.append(dict(mf._render_state.figure_floors))
        return deck(False), deck(True)
    drawn, sibling = mf.plan_figure_floors("fx-type2-deck", draw_both)
    assert draws == [{}, {1: 4}]
    assert drawn[1][1].meta["stack_tiers"]["figure"] == sibling[1][1].meta["stack_tiers"]["figure"] == 4
    assert mf.deck_set_figures("fx-type2-deck") == {1: 4}     # the other copy's call reads it (plan_deck)
    mf.plan_figure_floors("fx-type2-even", lambda: (deck(False), deck(False)))
    assert mf.deck_set_figures("fx-type2-even") == {}


def test_s3_a_redraw_from_its_recipe_keeps_the_decks_figure_floor(monkeypatch, tmp_path):
    from src import multi_format as mf
    seen = []

    class Stop(Exception):
        pass

    def render(self, *a, **k):
        seen.append(dict(mf._render_state.figure_floors))
        raise Stop
    monkeypatch.setattr(mf.MultiFormatGenerator, "_render_carousel_slide", render)
    recipe = {"archetype": "colossal_stat", "photo": "p.jpg", "photo_next": "p.jpg", "card": {}, "index": 1,
              "total": 7, "figure_floor": 4}
    with pytest.raises(Stop):
        mf.redraw_carousel_slide(tmp_path / "carousel_slide_02.jpg", recipe)
    assert seen == [{1: 4}]


def _unit_rows(stat, referent="", figure=0):
    from PIL import Image, ImageDraw

    from src import multi_format as mf
    gen = mf.MultiFormatGenerator()
    px = gen._px(1440)
    d = ImageDraw.Draw(Image.new("RGB", (1440, 1800)))
    rows, _ = gen._rows(d, px, "ANCIENT COOLING", "", 1440 - 2 * px(gen.MARGIN), stat=stat, h_spec=(84, 52),
                        referent=referent, tiers={"heading": 0, "figure": figure, "body": 0})
    return [r for r in rows if r["name"] == "stat" and r.get("part") in ("unit", "tail")]


def test_s3_ruling_8_the_dimension_word_stays_bone_beside_the_gold_unit():
    # lander round 2: the unit colour change was reverted (a ruling's reversal needs a blind A/B/C first)
    from src import brand
    from src.multi_format import figure_colour
    unit = {r["text"]: r["fill"] for r in _unit_rows("94–104 MILLION YEARS AGO")}
    assert unit["AGO"] == brand.BONE and figure_colour() in unit.values()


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


@pytest.mark.parametrize("window", [[84, 560, 996, 1100], [610, 560, 1058, 1100]])   # wide, and the Aswan-narrow 448
def test_s11_the_cover_disclosure_is_one_form_on_every_window(window):
    """S11: one form on every cover, wide or narrow window. rc87 (2026-12-21): the label is AI-GENERATED, one line
    (the two-line form was for the 29-character "AI ILLUSTRATION · NOT A PHOTO"), at the first size on both."""
    from PIL import Image

    from src import still_layout
    from src.cover_design import PROVENANCE_SIZES, _provenance
    lay = still_layout.Layout("cover", (1080, 1920), (0, 0, 1080, 1920))
    lay.meta["composition"] = {"image_box": window}
    _provenance(Image.new("RGBA", (1080, 1920), (90, 70, 50, 255)), lay)
    assert lay.meta["provenance"]["lines"] == ["AI-GENERATED"] and lay.meta["provenance"]["px"] == PROVENANCE_SIZES[0]


@pytest.mark.parametrize("raises", [False, True])
def test_s3_the_figure_floors_are_reset_when_the_deck_finishes(monkeypatch, tmp_path, raises):
    """Lander round 3 (review should-fix 2): the planned floors never outlive the deck on its thread. A real deck is
    drawn; its planner leaves floors set as plan_figure_floors does for a stat slide (then fails, when `raises`)."""
    from PIL import Image

    from src import multi_format as mf
    real = mf.plan_figure_floors

    def planner(key, draw_both):
        out = real(key, draw_both)
        mf._render_state.figure_floors = {1: 4}   # as plan_figure_floors leaves them for the deck's own draws
        if raises:
            raise RuntimeError("a slide failed")
        return out
    monkeypatch.setattr(mf, "plan_figure_floors", planner)
    photos = []
    for i in range(3):
        photos.append(tmp_path / f"0{i}.jpg")
        Image.new("RGB", (1200, 1500), (40 * i, 60, 90)).save(photos[-1])
    cards = [{"heading": "The dome", "body": "Built in concrete."}, {"heading": "The mix", "body": "Lime clasts."},
             {"heading": "Your view", "body": "Which mattered more?"}]
    payload = {"carousel_slides": cards, "title": "T", "poll": {}}
    gen = mf.MultiFormatGenerator()
    if raises:
        with pytest.raises(RuntimeError):
            gen.generate_carousel_sequence(photos, payload, tmp_path)
    else:
        assert len(gen.generate_carousel_sequence(photos, payload, tmp_path)) == 3
    assert mf._render_state.figure_floors == {}
