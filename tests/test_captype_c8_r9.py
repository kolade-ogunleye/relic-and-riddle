"""Captype c8 round 9 (lander rulings on round 8): the masthead-palette check with a margin and no waiver (the second
palettes' light-variant ink by construction), and YouTube's _kicker_font bounded to its token. The caption_dim margin
is tested in tests/test_cgate_c6_2026_11_28.py."""
import sys
from pathlib import Path

from PIL import Image

from src import brand, masthead
from src import youtube_thumbnail as yt
from src.brand_system import TYPE, tok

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


def test_the_youtube_kicker_is_reached_and_bounded_to_its_token():
    """_kicker_font is reachable (render: one headline line dropped, a short eyebrow to fill it) and is bounded to
    the wide kicker token; at the token its cap is under the feed floor, so the fill is a recorded drop, never a
    kicker grown to about 114 px."""
    seen = []
    real = yt._kicker_font

    def spy(text, width):
        f = real(text, width)
        seen.append(f)
        return f
    yt._kicker_font = spy
    try:
        meta = {}
        yt.render(Image.new("RGB", (1920, 1080), (70, 64, 58)),
                  {"line1": "SAHARA EYE", "line2": "THE EYE OF THE GREAT SAHARA DESERT", "eyebrow": "DESERT ANOMALY"},
                  meta=meta)
    finally:
        yt._kicker_font = real
    assert seen and all(f is None for f in seen)   # reached (render may ask on more than one pass), never a font
    assert meta["headline_fill_dropped"]["text"] == "DESERT ANOMALY" and "headline_fill_from" not in meta
    assert TYPE["wide"]["kicker"] == 40 and not hasattr(yt, "QUAL_PX")
    for width in (600, 1600, 10_000):
        assert yt._kicker_font("SAHARA EYE", width) is None
