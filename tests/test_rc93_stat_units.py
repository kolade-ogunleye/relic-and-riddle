"""A stat slide's figure keeps its whole unit, and a bare number never reads as a count of the heading (2026-12-25)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from src import figures
from src.multi_format import MultiFormatGenerator
from src.still_layout import Layout

CW, CH = 1440, 1800
WATER = "By one estimate, engineered pits held more than 18,000 cubic meters of stored water."


@pytest.mark.parametrize("body, drawn", [
    (WATER, "MORE THAN 18,000 CUBIC METERS"),
    ("It holds 1,200 cubic feet of grain.", "1,200 CUBIC FEET"),
    ("The dam holds 3.2 cubic kilometres of water.", "3.2 CUBIC KILOMETRES"),
    ("Workers dug out about 40,000 cubic yards of soil.", "ABOUT 40,000 CUBIC YARDS"),
    ("The granary stored 90,000 bushels of wheat.", "90,000 BUSHELS"),
])
def test_a_volume_is_drawn_with_its_unit(body: str, drawn: str) -> None:
    fig = figures.stat_figure(body)
    assert fig is not None and fig.drawn(era=True) == drawn
    assert not figures.truth_faults(drawn, [body])


def test_a_volume_without_its_unit_is_no_longer_true() -> None:
    assert figures.truth_faults("MORE THAN 18,000", [WATER])
    assert not figures.truth_faults("MORE THAN 18,000 CUBIC METRES", [WATER])   # one unit, either spelling


@pytest.mark.parametrize("body, heading, misreads", [
    ("Workers moved 2.5 million blocks.", "THE BLOCKS", False),
    ("The city had 1,200 wells.", "A WELL FOR EVERY STREET", False),
    ("The walls enclose 600 galleries.", "HIDDEN GALLERY", False),
    ("They stored 9,000 amphorae of oil.", "THE OIL PRESSES", True),
    ("The archive names 30,000 traders.", "CLAY TABLETS", True),
    ("Work ceased in 1656.", "THE BASALT TOMB", False),              # a year is a date
    ("It was begun about 2560 BC.", "THE GREAT PYRAMID", False),
    ("Up to 20,000 people lived here.", "THE LOWER LEVELS", False),   # its unit says what is counted
])
def test_a_bare_number_never_counts_what_the_heading_names(body: str, heading: str, misreads: bool) -> None:
    fig = figures.stat_figure(body)
    assert fig is not None and bool(figures.misread_count(fig, body, heading)) is misreads


def _slide(tmp_path: Path, heading: str, body: str) -> Layout:
    photo = tmp_path / "p.jpg"
    Image.effect_noise((2400, 1800), 40).convert("RGB").save(photo)
    gen = MultiFormatGenerator()
    lay = Layout("carousel", (CW, CH), gen._zone(CW, CH))
    gen._render_colossal_stat(photo, {"heading": heading, "body": body, "category": "scale"}, 4, CW, CH, lay=lay)
    return lay


def test_the_slide_draws_the_whole_volume_and_withholds_a_misleading_count(tmp_path) -> None:
    lay = _slide(tmp_path, "DHAKA WATER PITS", WATER)
    assert lay.meta["stat"] == "MORE THAN 18,000 CUBIC METERS"
    lay = _slide(tmp_path, "THE OIL PRESSES", "They stored 9,000 amphorae of oil.")
    assert "stat" not in lay.meta and lay.meta["stat_figure"]["faults"]
