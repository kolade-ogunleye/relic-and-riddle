"""Captype c8 round 9 (lander rulings on round 8): the masthead-palette check with a margin and no waiver (the second
palettes' light-variant ink by construction), and YouTube's _kicker_font bounded to its token. The caption_dim margin
is tested in tests/test_cgate_c6_2026_11_28.py."""
import sys
from pathlib import Path

from PIL import Image

from src import brand, masthead
from src import youtube_thumbnail as yt
from src.brand_system import tok

ROOT = Path(__file__).resolve().parent.parent


def _render_surfaces():
    sys.path.insert(0, str(ROOT / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a"))
    import render_surfaces
    return render_surfaces


def _stress_line():
    w, h, x0, base, size, reach, room = masthead.VALIDATION_FRAME
    ground = masthead.stress_ground(*masthead.BRIGHT_STRESS[1:])
    return masthead.plan(ground, x0, base, size, reach=reach, max_width=room, form="line")[2]


def test_the_palette_bar_is_the_gate_plus_a_margin():
    assert tok("contrast.masthead_palette") == round(tok("contrast.masthead_gate") + 0.1, 2) == 5.6


def test_no_evidence_palette_waives_the_masthead_palette_check():
    rs = _render_surfaces()
    assert not [p for p, w in rs.EVIDENCE_WAIVERS.items() if "masthead_palette" in w], rs.EVIDENCE_WAIVERS


def test_the_second_palettes_light_ink_is_constructed_to_the_bar_and_the_default_is_untouched():
    """Root cause (masthead.LIGHT_GROUND_MIN's note): the swapped INK (18, 14, 11) on the lift toward the swapped BONE
    read 5.49 on the stress ground. The ink moves toward black in linear light to (14, 11, 8) and the name reads 5.61;
    the default's INK and its 5.62 are untouched."""
    rs = _render_surfaces()
    with brand.use(brand.DEFAULT_BRAND, validate=False):
        r = masthead.light_ink_record()
        assert r["rgb"] == brand.DEFAULT_BRAND.colour("INK") and r["factor"] == 1.0
        assert _stress_line()["best_tried"] >= 5.6
    for display in ("Montserrat", None):
        cfg = rs.second_brand(brand, display)
        with brand.use(cfg, validate=False):
            r = masthead.light_ink_record()
            assert r["from"] == (18, 14, 11) and r["rgb"] == (14, 11, 8) and r["ok"]
            assert min(r["readings"].values()) < 5.6 <= min(r["after"].values())
            assert _stress_line()["best_tried"] >= tok("contrast.masthead_palette")


def test_without_the_construction_the_second_colours_fall_under_the_bar(monkeypatch):
    """Revert-sensitive: the palette's own INK as the light variant's name colour reads under the bar again."""
    rs = _render_surfaces()
    cfg = rs.second_brand(brand, None)
    with brand.use(cfg, validate=False):
        monkeypatch.setattr(masthead, "light_ink", lambda: cfg.colour("INK"))
        assert _stress_line()["best_tried"] < tok("contrast.masthead_palette")


def test_the_youtube_headline_fill_branch_is_gone():
    """Round 10 (lander ruling on round 9): the YouTube headline-fill kicker could never draw (its 40 px token's cap is
    2.45 px at 168 px wide, under the 7 px feed floor), so the branch is deleted: a lone headline line is set alone,
    with no fill attempted or recorded."""
    meta = {}
    _, plates = yt.render(Image.new("RGB", (1920, 1080), (70, 64, 58)),
                          {"line1": "SAHARA EYE", "line2": "THE EYE OF THE GREAT SAHARA DESERT",
                           "eyebrow": "DESERT ANOMALY"}, meta=meta)
    assert not {"headline_fill_from", "headline_fill_dropped"} & set(meta)
    assert "kicker" not in {n for n, _ in plates}
    assert not any(hasattr(yt, n) for n in ("_kicker_font", "_kicker_gap", "_draw_kicker", "QUAL_PX"))
