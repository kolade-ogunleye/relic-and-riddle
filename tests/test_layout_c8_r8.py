"""Layout c8 round 8 (lander ruling on round 7): every split slide's stack lies under the photograph's foot by
construction (Gol Gumbaz 1793278143 s02: the figure reached 155 px into the photo zone), and the then-and-now
documented-place search is gone (the divider band is the one construction)."""
import pytest

from src import multi_format, then_now
from tests.test_layout_c8_r3 import _photo

GEN = multi_format.MultiFormatGenerator
STAT = {"heading": "A FIGURE", "body": "By one estimate, a massive stone cornice projects outward by 11.5 feet."}
CARD = {"heading": "The eye of the desert", "body": "A ring of rock forty kilometres across, seen whole from orbit."}


def _slide(tmp_path, archetype, card):
    p = _photo(tmp_path)
    return GEN()._render_carousel_slide(archetype, p, p, card, 3, 7, {}, "", False, subject="SUBJECT")


def _text_top(lay):
    rec = lay.meta["layout_record"]
    return min(b[1] for b in rec["text_boxes"] if b[1] > 200)    # the masthead stands on the ink band at the top


def _clears(lay):
    """The stack's top ink lies ZONE_GAP or more under the photo zone's foot, and the recorded subject ends there.
    Restated 2026-12-02 (LF1, lander ruling on the early read): SPLIT_GAP is gone; split and zoned slides share the
    one ZONE_GAP (0)."""
    px = GEN._px(1440)
    z, rec = lay.meta["zones"], lay.meta["layout_record"]
    top = _text_top(lay)
    assert z["mode"] == "split" and top >= z["band_top"] + px(GEN.ZONE_GAP)
    assert rec["photo"]["out_box"][3] <= z["band_top"] and rec["subject_box"][3] <= top
    return z


@pytest.mark.parametrize("archetype", ["editorial_split", "blueprint", "comparison"])
def test_a_split_slides_band_ends_at_its_stack(tmp_path, archetype):
    _im, lay = _slide(tmp_path, archetype, CARD)
    z = _clears(lay)
    assert GEN._px(1440)(GEN.SPLIT_PHOTO_H) <= z["band_top"] == _text_top(lay) - GEN._px(1440)(GEN.ZONE_GAP)
    assert z["fallback"] is None


def test_the_figure_slide_takes_its_own_scale_ladder_under_the_first_band_position(tmp_path, monkeypatch):
    # the split's first position lowered until the figure stack (bottom-aligned) reaches above it at full scale,
    # but clears it on its ladder: the band keeps its position and the stack is set smaller (Gol Gumbaz s02's case)
    px = GEN._px(1440)
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", 300)      # design px: the figure stack clears it at full scale
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    z = _clears(lay)
    full = z["stack_top"]
    assert not z.get("stack_ladder") and z["fallback"] is None
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", round((full + 20) * 3 / 4))
    _im, lay = _slide(tmp_path, "colossal_stat", STAT)
    z = _clears(lay)
    assert z.get("stack_ladder") and z["fallback"] is None and z["band_top"] >= px(GEN.SPLIT_PHOTO_H)
    assert z["stack_top"] > full


@pytest.mark.parametrize("archetype, card", [("editorial_split", CARD), ("comparison", CARD),
                                             ("colossal_stat", STAT)])
def test_a_stack_that_cannot_clear_shrinks_the_photo_zone_the_one_ruled_fallback(tmp_path, monkeypatch, archetype,
                                                                                 card):
    monkeypatch.setattr(GEN, "SPLIT_PHOTO_H", 1200)     # design px: no stack clears it
    _im, lay = _slide(tmp_path, archetype, card)
    z = _clears(lay)
    assert z["fallback"] == "photo_zone_shrunk" and z["band_top"] < GEN._px(1440)(1200)


def test_the_then_and_now_place_search_is_gone():
    for name in ("marker_candidates", "plate_tier", "paper_gate", "ground_detail", "group_alpha",
                 "subject_side", "quieter_side", "glow_mask", "band_mask", "LAST_PAPER"):
        assert not hasattr(then_now, name), name
