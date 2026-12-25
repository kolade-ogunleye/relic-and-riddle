"""Design-freeze lane D (the carousel), cycle 1: invariants for the carry-in classes
(synthetic inputs, CI has no output/). Items 1 and 2 were the Story pictures', retired 2026-12-24.

3. The carousel stat slide draws its figure whole with its era (a descending BCE span was withheld for failing its own
   truth check; a BC year was drawn bare); an era-crossing span has no stat layout and is withheld, recorded.
4. A diagram slide holds a drawing only when its labels stay at the carousel's label floor as laid (the 9:16 scale
   drawing shrunk to ~0.4 of the slide drew 19 px labels against 36).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src import brand, figure_gate, figures, graphics, multi_format
from src.brand_system import label_floor_px
from src.multi_format import MultiFormatGenerator


# --------------------------------------------------------------------------------------- 3. the stat slide's era
def _stat(tmp_path, body):
    p = tmp_path / "photo.jpg"
    Image.new("RGB", (1200, 1600), (96, 84, 70)).save(p)
    return MultiFormatGenerator()._render_carousel_slide("colossal_stat", p, p, {"heading": "A FIGURE", "body": body},
                                                         3, 7, {}, "", False, subject="SUBJECT")


@pytest.mark.parametrize("body, drawn", [
    ("The site dates to between 9500 and 9000 BCE, before farming.", "9500–9000 BCE"),
    ("The pyramid was finished about 2560 BC by the crews.", "ABOUT 2560 BC"),
])
def test_the_stat_slide_draws_its_figure_whole_with_its_era(tmp_path, body, drawn):
    _im, lay = _stat(tmp_path, body)
    assert lay.meta["stat"] == drawn and lay.meta["stat_figure"]["drawn"] == drawn
    hedge, num, _unit, tail = figures.split_drawn(drawn)
    fills = {" ".join(p.text.split()): tuple(p.fill) for p in lay.plates["stat"]}
    assert fills[num] == tuple(multi_format.figure_colour())                   # the number gold
    era = drawn.split()[-1]
    assert fills[era] == tuple(brand.BONE)                                     # the era bone, never gold
    rec = next(e for e in lay.elements if e["name"] == "stat")
    assert figure_gate.figure_faults(rec["text"], figures.parse(body)) == []   # the gate passes it whole


def test_an_era_crossing_span_is_withheld_and_recorded(tmp_path):
    _im, lay = _stat(tmp_path, "The lines were made between 500 BC and 500 AD by two cultures.")
    assert "stat" not in lay.meta and "stat" not in lay.plates
    assert any("era-crossing" in f for f in lay.meta["stat_figure"]["faults"])


# --------------------------------------------------------------------------------------- 4. diagram legibility
def _poster(path: Path, size, box) -> Path:
    im = Image.new("RGB", size, brand.INK)
    ImageDraw.Draw(im).rectangle(box, outline=brand.GOLD, width=6)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def test_a_drawing_shrunk_under_the_label_floor_is_not_held(tmp_path):
    gen = MultiFormatGenerator()
    # the 9:16 scale drawing's real extent (most of the frame) on the slide: about 0.4 of its size
    big = _poster(tmp_path / "graphic_scale.jpg", (1080, 1920), (100, 300, 980, 1700))
    ok, rec = gen.diagram_legible(big, ((False, 2), (True, 2)))
    assert not ok and rec["label_px_at_least"] < rec["slide_floor_px"] == pytest.approx(label_floor_px(1440, 1800))
    # a drawing whose box the slide lays at >= 4/3 keeps the 9:16 floor's 27 px at >= 36
    small = _poster(tmp_path / "graphic_section.jpg", (1080, 1920), (300, 700, 760, 1060))
    ok, rec = gen.diagram_legible(small, ((False, 2), (True, 2)))
    assert ok and rec["label_px_at_least"] >= rec["slide_floor_px"]
    # a 16:9 drawing guarantees no floor of its own: never held
    wide = _poster(tmp_path / "graphic_route.jpg", (1920, 1080), (900, 500, 1000, 560))
    assert graphics.label_floor(1920, 1080) == 0 and not gen.diagram_legible(wide, ((False, 2),))[0]


def test_the_rule_is_the_label_floor_at_the_laid_scale():
    """The guard is the floor arithmetic, not a pinned size: poster floor x scale >= the slide's label floor."""
    gen = MultiFormatGenerator()
    for lines in (1, 2):
        for fb in (False, True):
            top, bottom, k = gen._diagram_fit((1080, 1920), (0, 0, 1080, 1920), 1440, fb, lines)
            assert 0 < top < bottom <= 1800 and k < 4 / 3      # a whole 9:16 frame never reaches the floor
