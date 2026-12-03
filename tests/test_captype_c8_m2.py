"""Captype c8 round M2 (lander rulings on review m1, 2026-12-03: S2-1..3, one cause: captype's discrete stack ladder
met layout's zone key floor once F4's exemption was gone). Each test fails with its change reverted.

M2-a: a photo zone's two constructions are ranked by the subject region's VISIBLE fraction first, then by its area in
the zone's clear rows (Gol Gumbaz IG s02 at foot 811: "full" filled the clear rows with a quarter of the region).
M2-c: the visible fraction ranks in a 2-point tie band; among the tied, the clipped area (int6's rule) decides.
M2-b: the stack ladder is per role (heading, figure, body in that order), each role the largest tier whose stack fits
under the key floor, never one scale stepping every role at once."""
import numpy as np
import pytest
from PIL import Image

from src import multi_format
from src import subject_region as sr
from tests.test_layout_c8_r3 import _photo

GEN = multi_format.MultiFormatGenerator
STAT = {"heading": "A FIGURE", "body": "By one estimate, a massive stone cornice projects outward by 11.5 feet."}
DEBATE = {"heading": "Lost ingenuity?", "body": "Was the gallery's echo an accident of its dome, or the plan?"}


def _hold(clean, out_box, s, tx, ty):
    crop = sr.held_crop(clean.size, out_box, s, tx, ty)
    return sr.Subject(sr.central(), out_box, crop, (0.15, 0.12, 0.85, 0.88)), (s, tx, ty), clean


# ---------------------------------------------------------------- M2-a
def test_held_visible_is_the_share_of_the_region_left_in_the_clear_rows():
    clean = Image.new("RGB", (1000, 1000))
    out_box, keep = (0, 0, 1440, 811), (0, 0, 1440, 691)
    assert sr.held_visible(_hold(clean, out_box, 0.6, 420, 0), keep) == pytest.approx(1.0)
    # a picture three times the zone's width: the region runs past both sides and the clear rows' foot
    v = sr.held_visible(_hold(clean, out_box, 3.0, -780, -1100), keep)
    assert v == pytest.approx(1440 * 691 / (2100 * 2280), abs=1e-4)
    assert sr.held_visible(None, keep) == 0.0


def test_a_crop_that_cuts_the_subject_never_wins_the_photo_zone_on_area(tmp_path, monkeypatch):
    """The m1 S2-1 shape: "zone" holds the whole region but small, "full" fills the clear rows with a fifth of it.
    Ranked on area (the reverted rule), "full" wins; on the visible fraction, "zone"."""
    p = _photo(tmp_path)
    clean = Image.new("RGB", (1000, 1000), (90, 90, 90))
    cw, chh, ph = 1440, 1800, 811

    def held(photo, out_box, keep, cover_to=None):
        return (_hold(clean, out_box, 3.0, -780, -1100) if tuple(cover_to) == (cw, chh)
                else _hold(clean, out_box, 0.6, 420, 0))
    monkeypatch.setattr(sr, "held_subject", held)
    rs = multi_format._render_state
    saved = {k: getattr(rs, k, None) for k in ("masthead_box", "window_rec", "held_subject", "drawn_view")}
    rs.masthead_box, rs.window_rec = None, []
    try:
        GEN()._split_ground(p, cw, chh, ph=ph)
        rec = rs.window_rec[-1]
    finally:
        for k, v in saved.items():
            setattr(rs, k, v)
    tried = {t["construction"]: t for t in rec["constructions"]}
    assert tried["full"]["subject_px"] > tried["zone"]["subject_px"]        # the area alone would pick "full"
    assert tried["zone"].get("picked") and not tried["full"].get("picked")
    assert tried["zone"]["visible"] == 1.0 and tried["full"]["visible"] < 0.25
    assert rec["held"] == [0.6, 420, 0]                                        # the drawn window is "zone"'s


def tie_band_pick(tried):
    """M2-c's rule on a window record's constructions: those within 2 points of the best visible fraction are tied;
    among them the larger clipped area wins, equal area keeps the first ("zone")."""
    top = max(t["visible"] for t in tried)
    tied = [t for t in tried if top - t["visible"] <= 0.02 + 1e-4]
    return max(tied, key=lambda t: (t["subject_px"], -tried.index(t)))["construction"]


def test_the_photo_zone_picks_in_the_visible_tie_band_then_the_larger_area(tmp_path):
    sr.clear_cache()
    p = tmp_path / "p.jpg"
    Image.fromarray((np.random.default_rng(4).random((1600, 2400, 3)) * 140 + 50).astype("uint8")).save(p)
    _im, lay = GEN()._render_carousel_slide("immersive", p, p, {"heading": "The eye of the desert", "body": (
        "A ring of rock forty kilometres across, seen whole from orbit.")}, 1, 5, {}, "", False)
    w = next(x for x in lay.meta["windows"] if x.get("constructions"))
    tried = w["constructions"]
    picked = [t for t in tried if t.get("picked")]
    assert len(picked) == 1
    assert picked[0]["construction"] == tie_band_pick(tried)


# M2-c (lander ruling on the M2 hand-back): the visible fraction ranks in a 2-point tie band. Each case fails one
# reverted rule: "strict" = visible first as a strict key (M2's rule), "area" = the clipped area alone (int6's rule).
@pytest.mark.parametrize("zone_s, full_s, vis, expect, fails", [
    # "full" fills more area and is 1 point less visible: tied, the area decides
    (0.6, 3.0, {"zone": 1.0, "full": 0.99}, "full", "strict"),
    # exactly 2 points: still tied
    (0.6, 3.0, {"zone": 1.0, "full": 0.98}, "full", "strict"),
    # "zone" fills more area and is 1.5 points less visible: tied, "zone" (the strict key picks "full")
    (3.0, 0.6, {"zone": 0.985, "full": 1.0}, "zone", "strict"),
    # 2.1 points: outside the band, visibility decides against the larger area
    (0.6, 3.0, {"zone": 1.0, "full": 0.979}, "zone", "area"),
    (3.0, 0.6, {"zone": 0.9, "full": 0.95}, "full", "area"),
])
def test_the_photo_zone_ties_visible_fractions_within_two_points_and_the_area_decides(
        tmp_path, monkeypatch, zone_s, full_s, vis, expect, fails):
    p = _photo(tmp_path)
    clean = Image.new("RGB", (1000, 1000), (90, 90, 90))
    cw, chh, ph = 1440, 1800, 811
    form = {0.6: (0.6, 420, 0), 3.0: (3.0, -780, -1100)}

    def held(photo, out_box, keep, cover_to=None):
        return _hold(clean, out_box, *form[full_s if tuple(cover_to) == (cw, chh) else zone_s])
    monkeypatch.setattr(sr, "held_subject", held)
    monkeypatch.setattr(sr, "held_visible", lambda h, keep: vis["full" if h[1][0] == full_s else "zone"])
    rs = multi_format._render_state
    saved = {k: getattr(rs, k, None) for k in ("masthead_box", "window_rec", "held_subject", "drawn_view")}
    rs.masthead_box, rs.window_rec = None, []
    try:
        GEN()._split_ground(p, cw, chh, ph=ph)
        rec = rs.window_rec[-1]
    finally:
        for k, v in saved.items():
            setattr(rs, k, v)
    tried = {t["construction"]: t for t in rec["constructions"]}
    big = "full" if full_s > zone_s else "zone"
    assert tried[big]["subject_px"] > tried["zone" if big == "full" else "full"]["subject_px"]
    strict = max(("zone", "full"), key=lambda n: (vis[n], tried[n]["subject_px"]))
    assert {"strict": strict, "area": big}[fails] != expect          # the reverted rule would pick the other
    assert [n for n, t in tried.items() if t.get("picked")] == [expect]
    assert rec["held"] == [float(v) for v in form[full_s if expect == "full" else zone_s]]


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
