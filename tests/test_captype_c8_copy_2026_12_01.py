"""Freeze cycle 8, stream CAPTYPE item 3 (copy and system fixes), 2026-12-01: each rule at the level production calls it.

- REFERENT_RULE (figures): every drawn length names what it measures, in the signed text's own words (panel 9
  AD-P9-03 Gol Gumbaz "ESTIMATED / 144 FT / MASSIVE SCALE", AD-B-04-yt-ref Aswan "ROUGHLY 137-138 FT").
- UNIT_FORM_RULE (typography): one drawn form per unit on every still surface (AD-*-10-units: LBS / lb).
- BADGE_FORM_RULE (video_composer): one AI badge form per format, the one-line corner (AD-A/C-11-badge-enc, TY-F2).
- WORDMARK_FORM_RULE (masthead): one wordmark form per surface type (TY-B1/D2, TY-R2-MASTFORM, BC-01, BC-B1).
- BC-MT1 (brand_system): the motion module constants are system tokens, values unchanged.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src import brand, figures, masthead, typography
from src import video_composer as vc
from src.brand_system import SYSTEM_TOKENS, tok

ROOT = Path(__file__).resolve().parents[1]
GOL = "By one estimate, the central dome has an external diameter of 44 meters (144 feet)."
ASWAN_SHEET = "Surveys place the completed monument's length between roughly 41.75 metres and 42 metres, with " \
              "calculations of the finished obelisk's weight ranging from nearly 1,090 tonnes to 1,168 tonnes."
ASWAN_NARRATION = ("Surveys place the completed monument's length between roughly 137 and 138 feet (41.75 to 42 m), "
                   "with finished weight calculations ranging from nearly 1,090 to 1,168 tonnes.")


# ------------------------------------------------------------------------------------------------ REFERENT_RULE
def test_a_stat_length_names_its_dimension_from_its_own_clause():
    fig = figures.stat_figure(GOL, "imperial")
    assert fig.drawn() == "ESTIMATED 144 FT" and not fig.tail
    assert figures.stat_referent(fig, GOL) == "EXTERNAL DIAMETER"


def test_a_span_and_its_own_words_never_break_the_clause():
    # the AND joining a span's two ends, and the figure's own words, are no clause break (the span was unnamed)
    fig = figures.stat_figure(ASWAN_SHEET, None)
    assert fig.hi and figures.stat_referent(fig, ASWAN_SHEET) == "LENGTH"
    body = "Surveys place its length between roughly 137 feet (41.75 m) and 138 feet (42 m)."
    m = re.search("138 feet", body)
    assert figures.figure_referent(body, m.start(), m.end()) == "LENGTH"
    # a real clause break still stops it
    assert figures.figure_referent("It is long and it weighs 40 km.", 25, 30) == ""


def test_no_referent_is_invented_and_a_non_length_needs_none():
    body = "By one estimate, the mine excavations descend to 327 meters below the surface."
    assert figures.stat_referent(figures.stat_figure(body, None), body) == ""
    weight = "It held over 13,000 pounds of amber."
    assert figures.stat_referent(figures.stat_figure(weight, None), weight) == ""   # a mass names its own measure
    tall = "The tower is 144 feet tall."
    assert figures.stat_referent(figures.stat_figure(tall, None), tall) == ""        # its own tail word names it


def test_the_stat_slide_draws_the_referent_in_the_dimension_slot():
    from src.multi_format import MultiFormatGenerator
    gen = MultiFormatGenerator()
    px = gen._px(1440)
    d = ImageDraw.Draw(Image.new("RGB", (1440, 1800)))
    rows, _ = gen._rows(d, px, "MASSIVE SCALE", GOL, 1200, stat="ESTIMATED 144 FT", referent="EXTERNAL DIAMETER")
    stat = [r for r in rows if r["name"] == "stat"]
    # integration of items 2 and 3 (2026-12-01): at the figure's token size a multi-word unit sets as the two-line
    # lockup beside the figure (item 2's stack), so the referent may take two tail rows; its words and order hold
    head = [(r["text"], r.get("part")) for r in stat if r.get("part") != "tail"]
    assert head == [("ESTIMATED", "hedge"), ("144", "number"), ("FT", "unit")] or head == [
        ("ESTIMATED", "hedge"), ("144", "number")]
    assert " ".join(r["text"] for r in stat if r.get("part") in ("tail", "unit")).endswith("EXTERNAL DIAMETER")
    assert all(r["fill"] == brand.BONE for r in stat if r.get("part") == "tail")


def test_the_hero_reads_the_narrations_dimension_where_the_sheet_signs_another_unit():
    from src.cover_design import figure_check
    copy = {"line1": "EGYPT'S LARGEST", "line2": "CRACKED OBELISK", "badge": "ROUGHLY 137–138 FT"}
    got = figure_check(copy, {"facts": [{"id": "f1", "statement": ASWAN_SHEET}]},
                       {"narration_script": ASWAN_NARRATION})
    assert got["unit"] == "FT" and got["dimension"] == "LENGTH"


# ------------------------------------------------------------------------------------------------ UNIT_FORM_RULE
# Restated 2026-12-02 (lander ruling R11, round 11b-2: one unit form per run ACROSS surfaces): the run's form is the
# narration's, so with a narration that says "pounds" every LBS / LB variant draws POUNDS; without a narration the
# variant rule alone holds (LBS -> LB), as this pin first said.
@pytest.mark.parametrize("text, want", [
    ("Est. over 13,000 lbs", "Est. over 13,000 pounds"),
    ("OVER 13,000 LBS", "OVER 13,000 POUNDS"),
    ("5-10 lbs", "5-10 pounds"),
    ("13,000 POUNDS", "13,000 POUNDS"),
    ("13,000 lb", "13,000 pounds"),
])
def test_one_drawn_form_per_unit(text, want):
    assert typography.spoken_units(text, "it held over 13,000 pounds (6 tonnes) of amber") == want


@pytest.mark.parametrize("text, want", [("Est. over 13,000 lbs", "Est. over 13,000 lb"), ("OVER 13,000 LBS", "OVER 13,000 LB"),
                                        ("13,000 POUNDS", "13,000 POUNDS"), ("13,000 lb", "13,000 lb")])
def test_one_drawn_form_per_unit_without_a_narration(text, want):
    assert typography.house_units(text) == want


def test_the_unit_variants_come_from_the_table():
    assert typography.unit_variants() == {"lbs": "lb"}


# ------------------------------------------------------------------------------------------------ BADGE_FORM_RULE
@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_one_badge_form_per_format(size):
    geos = [vc.recon_badge_geometry(*size, corner) for corner in vc.RECON_BADGE_CORNERS]
    assert {len(g["lines"]) for g in geos} == {1}
    assert {g["plate"] for g in geos} == {geos[0]["plate"]}
    assert all(g["lines"][0][0] == vc.RECON_BADGE_LABEL for g in geos)


# ------------------------------------------------------------------------------------------------ WORDMARK_FORM_RULE
@pytest.mark.parametrize("surface", masthead.HOOK_SURFACES)
def test_one_wordmark_form_per_surface_type(surface):
    """Restated 2026-12-01 (lander ruling F7 on the independent review: a token breached by rule is not a ceiling): a
    carousel cover takes the stacked form where its one-line group is over masthead.hook_ratio_max of the first title
    row; the YouTube thumbnail keeps its one-line mark at any row (ruling C3)."""
    assert masthead.stack_lines() is not None   # the brand has a stacked form: the rule, not the name, decides
    assert masthead.WORDMARK_FORMS[surface] == "line"
    assert masthead.hook_form(64.0, 4000.0, 0.0, surface) == "line"
    narrow = masthead.hook_form(64.0, 20.0, 0.0, surface)
    assert narrow == ("stacked" if surface in masthead.STACK_WHERE_LINE_BREAKS else "line")
    if surface not in masthead.STACK_WHERE_LINE_BREAKS:
        rec = masthead.hook_record(surface, "line", 500.0, 20.0, 64.0)
        assert rec["at_ceiling"] and "one-line form" in rec["reason"]


def test_the_youtube_thumbnail_stacks_only_where_its_type_is_ruled_stacked():
    src = (ROOT / "src" / "youtube_thumbnail.py").read_text(encoding="utf-8")
    assert 'masthead.surface_form("YouTube thumbnail") == "stacked"' in src


# ------------------------------------------------------------------------------------------------ BC-MT1
MOTION = {"end_card": {"BELL_AT": ("motion.bell_at", 1.95), "LANDSCAPE_PUSH": ("motion.landscape_push", 0.02),
                       "LOOP_DIM": ("motion.loop_dim", 0.4)},
          "design_cards": {"HOOK_SECONDS": ("motion.hook_seconds", 1.5), "CAPTION_CLEAR": ("motion.caption_clear", 1.40),
                           "REVEAL": ("motion.reveal", 0.40)}}


@pytest.mark.parametrize("mod", sorted(MOTION))
def test_motion_values_are_tokens_with_their_values_unchanged(mod):
    import importlib
    m = importlib.import_module(f"src.{mod}")
    tree = ast.parse((ROOT / "src" / f"{mod}.py").read_text(encoding="utf-8"))
    bound = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    for name, (token, value) in MOTION[mod].items():
        assert name not in bound, f"{mod}.{name} is still a module constant"
        assert token in SYSTEM_TOKENS and tok(token) == pytest.approx(value)
        assert getattr(m, name) == pytest.approx(value)


def test_a_motion_token_reaches_what_its_renderer_draws():
    from src import end_card
    from src import design_cards as dc
    probe = brand.DEFAULT_BRAND.derive("bc-mt1 probe", system={"motion.landscape_push": 0.01, "motion.bell_at": 2.1,
                                                               "motion.loop_dim": 0.3, "motion.reveal": 0.5})
    before = (end_card.landscape_zoom_at(10.0), end_card.motion("BELL_AT"), end_card.LOOP_DIM, dc._reveal())
    with brand.use(probe, validate=False):
        during = (end_card.landscape_zoom_at(10.0), end_card.motion("BELL_AT"), end_card.LOOP_DIM, dc._reveal())
    assert during == pytest.approx((1.01, 2.1, 0.3, 0.5)) and before == pytest.approx((1.02, 1.95, 0.4, 0.4))
