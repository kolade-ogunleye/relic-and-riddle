"""Freeze cycle 8, captype round 11b-1: the accent bar is a src brand check (ruling R8) and the Story pointer's room is
built from its drawn token (ruling R10). R7 (the font-site lister) is in tests/test_captype_c8_r7_font_roles.py."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src import brand, multi_format

ROOT = Path(__file__).resolve().parent.parent


def _rs():
    sys.path.insert(0, str(ROOT / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a"))
    import render_surfaces
    return render_surfaces


# ------------------------------------------------------------------------------------------------ R8

def test_r8_the_accent_bar_is_a_configure_check_for_every_brand():
    """A brand whose accent misses the drawn bar (8.40) on INK or INK2 is refused at configure, the message naming the
    retune. The red/blue-swapped gold (48, 182, 242) on the default grounds: 8.38 on INK, 7.70 on INK2, retuned by
    lightness to (71, 190, 243) (the second palettes' own INK2 gives their (75, 191, 244))."""
    assert "accent_bar" in brand.VALIDATION_CHECKS
    base = brand.DEFAULT_BRAND
    short = base.derive("Short accent", palette={**base.palette, "GOLD": (48, 182, 242)})
    got = brand.accent_bar_problems(short)
    assert len(got) == 1 and "under the drawn bar 8.40:1" in got[0] and "7.70:1 on INK2" in got[0]
    assert "retunes it to (71, 190, 243)" in got[0]
    before = brand.active()
    with pytest.raises(brand.BrandRefused, match="accent GOLD"):
        brand.configure(short)
    assert brand.active() is before   # a refused brand never becomes the active one
    # the retune is the construction: the retuned brand passes
    fixed = base.derive("Retuned accent", palette={**base.palette, "GOLD": brand.accent_to_bar(
        (48, 182, 242), [base.colour(k) for k in brand.ACCENT_GROUNDS])})
    assert brand.accent_bar_problems(fixed) == []


def test_r8_an_accent_no_lightness_can_lift_is_refused_without_a_retune():
    base = brand.DEFAULT_BRAND
    grey = base.derive("Grey panel", palette={**base.palette, "INK2": (128, 128, 128)})
    got = brand.accent_bar_problems(grey)
    assert len(got) == 1 and "no lightness of its hue reaches the bar" in got[0]
    with pytest.raises(ValueError):
        brand.accent_to_bar(grey.colour("GOLD"), [grey.colour(k) for k in brand.ACCENT_GROUNDS])


@pytest.mark.parametrize("which", ["default", "second", "second-colours", "third"])
def test_r8_every_shipped_and_evidence_brand_meets_the_accent_bar(which):
    rs = _rs()
    cfg = {"default": lambda: brand.DEFAULT_BRAND, "second": lambda: rs.second_brand(brand),
           "second-colours": lambda: rs.second_brand(brand, None), "third": lambda: rs.third_brand(brand)}[which]()
    assert brand.accent_bar_problems(cfg) == []


def test_r8_the_evidence_tool_keeps_no_copy_of_the_rule():
    rs = _rs()
    assert not hasattr(rs, "accent_to_bar") and not hasattr(rs, "ACCENT_GROUNDS")


# ------------------------------------------------------------------------------------------------ R10

# ------------------------------------------------------------------------------------------------ int6 merge
@pytest.mark.parametrize("facebook", [False, True], ids=["ig", "fb"])
def test_merge_the_zoned_colossal_stat_names_what_its_figure_measures(tmp_path, facebook):
    """int6 merge (2026-12-02, r3 merge resolution 3): layout's zoned colossal stat (_split_zoned) is passed the
    referent, so Gol Gumbaz's figure is drawn with what it measures (captype F6), never as a bare "144 FEET"; on
    Facebook its keep reads LF1's band_first (resolution 6)."""
    from PIL import Image
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1600, 1200), (120, 112, 100)).save(photo, quality=90)
    card = {"heading": "MASSIVE SCALE",
            "body": "The dome spans an estimated external diameter of 144 feet (44 m) over the hall below."}
    _im, lay = multi_format.MultiFormatGenerator()._render_carousel_slide(
        "colossal_stat", photo, photo, card, 6, 7, {}, "", facebook, subject="SUBJECT")
    assert lay.meta["stat_figure"]["referent"] == "EXTERNAL DIAMETER"
    drawn = " ".join(str(e.get("text") or "") for e in lay.elements)
    assert "EXTERNAL" in drawn and "DIAMETER" in drawn, drawn
