"""Captype c8 round M2 (lander rulings on review m1, 2026-12-03: S2-1..3, one cause: captype's discrete stack ladder
met layout's zone key floor once F4's exemption was gone). Each test fails with its change reverted.

M2-b: the stack ladder is per role (heading, figure, body in that order), each role the largest tier whose stack fits
under the key floor, never one scale stepping every role at once."""

from src import multi_format
from tests.test_layout_c8_r3 import _photo

GEN = multi_format.MultiFormatGenerator
STAT = {"heading": "A FIGURE", "body": "By one estimate, a massive stone cornice projects outward by 11.5 feet."}
DEBATE = {"heading": "Lost ingenuity?", "body": "Was the gallery's echo an accident of its dome, or the plan?"}


# ---------------------------------------------------------------- M2-b
def test_the_stack_ladder_is_per_role_heading_then_figure_then_body():
    lad = GEN._stack_ladder((1.0, 0.92, 0.84, 0.76, 0.7), True, True, True, 1440)
    tiers = [t for _s, t in lad]
    assert tiers[0] == {"heading": 0, "figure": 0, "body": 0} and lad[0][0] == 1.0
    # the body steps first (its one tier), then the figure, the heading last
    assert tiers[1] == {"heading": 0, "figure": 0, "body": 1} and lad[1][0] == 0.92
    assert [t["figure"] for t in tiers[:10]] == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
    assert all(t["heading"] == 0 for t in tiers[:10]) and tiers[10]["heading"] == 1
    assert tiers[-1] == {"heading": 1, "figure": 4, "body": 1}
    # a slide whose roles have no tiers keeps one set, then the old scales (gaps and the kicker's whole step only)
    lad = GEN._stack_ladder((1.0, 0.92, 0.84, 0.76, 0.7), False, False, False, 1440)
    assert [s for s, _t in lad] == [1.0, 0.92, 0.84, 0.76, 0.7]
    assert all(t == {"heading": 0, "figure": 0, "body": 0} for _s, t in lad)


def _slide(tmp_path, archetype, card):
    p = _photo(tmp_path)
    return GEN()._render_carousel_slide(archetype, p, p, card, 3, 7, {}, "", False, subject="SUBJECT")


def test_a_figure_stack_that_fits_by_stepping_the_body_keeps_its_figure_on_its_step(tmp_path, monkeypatch):
    """One scale stepped the figure and the body together (the figure fell a step where the body's step alone
    fits); the per-role ladder steps the body and keeps the figure."""
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", 300)      # design px: the figure stack clears it at its first tiers
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    full = lay.meta["zones"]["stack_top"]
    assert lay.meta["stack_tiers"] == {"heading": 0, "figure": 0, "body": 0, "gap_scale": 1.0}
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", round((full + 4) * 3 / 4))   # the body's step alone clears it
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    z, t = lay.meta["zones"], lay.meta["stack_tiers"]
    assert z.get("stack_ladder") and z["fallback"] is None
    assert t["figure"] == 0 and t["body"] == 1


def test_a_figure_stack_steps_its_figure_before_its_body_tier_is_the_last_left(tmp_path, monkeypatch):
    """The body keeps its token while a figure step with it fits only after the body's own step does not: the
    figure steps once the body step alone does not clear the floor, and the body returns to its token when that
    figure step with the body's token fits."""
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", 300)
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    full = lay.meta["zones"]["stack_top"]
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", round((full + 60) * 3 / 4))  # more than the body's step clears
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    t = lay.meta["stack_tiers"]
    assert lay.meta["zones"]["fallback"] is None and t["figure"] >= 1


def test_a_debate_stack_that_fits_by_stepping_the_body_keeps_its_heading_on_its_first_tier(tmp_path, monkeypatch):
    """m1 S2-2 (IG s07: the debate heading 149.33 -> 128 where the body's step alone fits): the heading keeps
    display_m while a body tier fits; one scale had dropped both."""
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", 300)      # design px: the debate stack clears it at its first tiers
    _im, lay = _slide(tmp_path, "debate", DEBATE)
    z = lay.meta["zones"]
    assert lay.meta["stack_tiers"] == {"heading": 0, "body": 0, "figure": 0, "gap_scale": 1.0}
    full = z["stack_top"]
    # the floor a few px under the full-tier stack's top: the body's tier (48 -> 45.33 x its lines) clears it
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", round((full + 4) * 3 / 4))
    _im, lay = _slide(tmp_path, "debate", DEBATE)
    z, t = lay.meta["zones"], lay.meta["stack_tiers"]
    assert z.get("stack_ladder") and z["fallback"] is None
    assert t["heading"] == 0 and t["body"] == 1
