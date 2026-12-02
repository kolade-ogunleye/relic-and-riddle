"""Maps16 round 6b-2 (lander rulings on round 6b-1, 2026-12-02).

Hal Saflieni 9:16 (option 2): a dot's leader may run past MAP_LEADER_MAX, up to MAP_LEADER_OWN_GROUND_MAX (twice it),
ONLY when the site's own landmass is all that keeps every standard leader place off it. Other ground in the way keeps
the standard leader and the ruled fallback."""
import logging
import math

import numpy as np

from src import graphics

W, H = 1080, 1920
DOT = (540.0, 900.0)


def _disc(r_out: float, r_in: float = 0.0) -> np.ndarray:
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.hypot(xx - DOT[0], yy - DOT[1])
    return (d <= r_out) & (d >= r_in)


def test_the_cap_is_twice_the_standard_leader() -> None:
    assert graphics.MAP_LEADER_OWN_GROUND_MAX == 2 * graphics.MAP_LEADER_MAX


def test_own_island_alone_in_the_way_takes_a_longer_leader_clear_of_it(caplog) -> None:
    own = _disc(70)
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own, own)
    assert "longer leader" in caplog.text
    assert "no clear place for the site's name on a leader" not in caplog.text
    assert graphics.MAP_LEADER_MAX + 0.5 < math.dist(*lay.leader) <= graphics.MAP_LEADER_OWN_GROUND_MAX + 0.5
    air = graphics.MARKER_LABEL_CLEAR
    x0, y0, x1, y1 = (int(v) for v in lay.label_box)
    assert not own[max(0, y0 - air):y1 + air, max(0, x0 - air):x1 + air].any(), lay.label_box


def test_other_ground_in_the_way_keeps_the_standard_leader_and_the_ruled_fallback(caplog) -> None:
    own = _disc(10)
    other = _disc(85, 75)     # a separate islet ring round the site: not the site's own ground
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own | other, own)
    assert "longer leader" not in caplog.text
    assert "no clear place for the site's name on a leader" in caplog.text
    assert math.dist(*lay.leader) <= graphics.MAP_LEADER_MAX + 0.5


def test_own_island_past_the_cap_keeps_the_ruled_fallback(caplog) -> None:
    own = _disc(160)
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own, own)
    assert "longer leader" not in caplog.text
    assert "no clear place for the site's name on a leader" in caplog.text
    assert math.dist(*lay.leader) <= graphics.MAP_LEADER_MAX + 0.5


def _two_row_plate(one_plate: bool, keep_off=()):
    from PIL import Image

    from src import brand
    from src.graphics import get_font
    from src.typography import plan_label
    ground = Image.new("RGB", (1080, 1920), (150, 140, 125))
    font = get_font(brand.TEXT_FONT, 36, weight=700)
    rows = [((540, 900), "KAILASA TEMPLE,", font, "ms", 0), ((540, 950), "ELLORA CAVES", font, "ms", 0)]
    plates, rec = plan_label(ground, rows, (brand.BONE,), target=brand.TEXT_CONTRAST, only=("plate", 0),
                             extra=graphics.plate_ring_extra(rows, 1080), one_plate=one_plate, keep_off=keep_off)
    assert rec.get("shown"), rec
    return [p.backing.parent.box for p in plates]


def test_a_two_row_name_plate_is_one_rounded_shape_not_stepped() -> None:
    """Review F5: each row's band of a two-row map name is as wide as the widest, so the plate's outline is one
    rounded rectangle (top corners on the top row, bottom corners on the bottom row), not a stair-step.
    Revert: plan_label's one_plate ignored (each row its own width)."""
    stepped = _two_row_plate(False)
    assert abs(stepped[0][0] - stepped[1][0]) > 2   # the rows differ: the old plate stepped
    top, bottom = _two_row_plate(True)
    assert (top[0], top[2]) == (bottom[0], bottom[2]), (top, bottom)
    assert top[3] == bottom[1]   # the bands meet: one shape
    assert top[0] <= min(stepped[0][0], stepped[1][0]) and top[2] >= max(stepped[0][2], stepped[1][2])


def test_the_one_plate_still_keeps_off_its_marker() -> None:
    """F4 stays binding: a keep_off box beside the shorter row still cuts that row's band back."""
    top, bottom = _two_row_plate(True)
    pin = (bottom[2] - 30, bottom[1] + 8, bottom[2] + 10, bottom[3] - 8)
    _top2, bottom2 = _two_row_plate(True, keep_off=(pin,))
    assert bottom2[2] < pin[0], (bottom2, pin)
