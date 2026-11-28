"""Design freeze cycle 7, MAP stream (panel 8 items 1 and 4; queue/PANEL8-RESULT.md). Lander's rulings M1-M5.

M3: land must not read as sea in any palette: brand.map_land_sea_problems, checked at configure (map_fill_problems).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src import brand

ROOT = Path(__file__).resolve().parents[1]
QF35A = ROOT / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a"


def _render_surfaces():
    if str(QF35A) not in sys.path:
        sys.path.insert(0, str(QF35A))
    import render_surfaces
    return render_surfaces


# ---------------------------------------------------------------------------------------------------------------- M3
def test_m3_the_default_palette_passes_the_land_sea_check_unchanged():
    assert brand.map_land_sea_problems(brand.DEFAULT_BRAND) == []
    assert brand.map_fill_problems(brand.DEFAULT_BRAND) == []
    # the default's measures, as the rule states them: every land over its water by >= MAP_LAND_SEA_DL L*
    for land, waters in brand.MAP_LAND_WATER:
        for water in waters:
            dl = brand._lab(brand.DEFAULT_BRAND.colour(land))[0] - brand._lab(brand.DEFAULT_BRAND.colour(water))[0]
            assert dl >= brand.MAP_LAND_SEA_DL, (land, water, dl)


def _old_swap():
    """The test palette as panel 8 saw it (every colour red/blue swapped): land blue, sea brown near-black."""
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    return base.derive("old second", palette=pal)


def test_m3_a_palette_whose_land_reads_as_water_is_refused_at_configure_naming_both_tokens():
    old = _old_swap()
    probs = brand.map_land_sea_problems(old)
    # the land in the water family, named with the water token it is taken for
    assert any(p.startswith("map land HOME_TINT") and "water family of SEA_" in p for p in probs), probs
    # the sea in a land colour is out of the water family
    assert any(p.startswith("map water SEA_TOP") and "not in the water family" in p for p in probs), probs
    with pytest.raises(brand.BrandRefused) as e:
        brand.configure(old)
    assert "HOME_TINT" in str(e.value) and "SEA_" in str(e.value)
    assert brand.active() is brand.DEFAULT_BRAND


def test_m3_lightness_order_land_darker_than_its_water_is_refused():
    dark = brand.DEFAULT_BRAND.derive("dark land", palette={"LAND_TINT": (16, 18, 22)})
    probs = brand.map_land_sea_problems(dark)
    assert any("map land LAND_TINT" in p and "reads as water SEA_TOP" in p for p in probs), probs
    olive_sea = brand.DEFAULT_BRAND.derive("olive sea", palette={"SEA_DEEP": (30, 34, 10)})
    assert any(p.startswith("map water SEA_DEEP") for p in brand.map_land_sea_problems(olive_sea))


@pytest.mark.parametrize("display", ["Montserrat", None])
def test_m3_the_test_palettes_map_tokens_pass_and_still_move_every_role(display):
    rs = _render_surfaces()
    cfg = rs.second_brand(brand, display)
    assert brand.map_fill_problems(cfg) == []
    base = brand.DEFAULT_BRAND
    for role in rs.SECOND_LAND + rs.SECOND_WATER + ("GLOBE_HOME",):
        assert tuple(cfg.colour(role)) != tuple(base.colour(role)), role
    # the rest of the test palette is the red/blue swap as before
    gold = base.colour("GOLD")
    assert tuple(cfg.colour("GOLD")) == (gold[2], gold[1], gold[0])
