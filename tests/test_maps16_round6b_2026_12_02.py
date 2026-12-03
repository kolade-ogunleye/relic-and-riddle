"""Maps16 round 6b-1 (lander rulings on round 6a, 2026-12-02): a dot's name on a leader keeps off the site's own
island's shape, not its bounding box. The box held the sea round a diagonal island as well; with the dot inside it,
nearer its edges than MARKER_LABEL_CLEAR plus the longest leader on every side, no leader place was clear and the
name fell back over the island (Hal Saflieni 16:9)."""
import logging
import math

import numpy as np

from src import graphics


def _diagonal_island():
    """A 1920 x 1080 frame: one island lying NW-SE, its dot on it 90-150 px inside every edge of its box."""
    import cv2
    width, height = 1920, 1080
    part = np.zeros((height, width), np.uint8)
    cv2.fillPoly(part, [np.array([(780, 400), (840, 380), (1020, 560), (960, 628)], np.int32)], 1)
    return width, height, part.astype(bool)


def test_a_leader_name_takes_the_sea_beside_a_diagonal_island(caplog) -> None:
    width, height, part = _diagonal_island()
    anchor = (930.0, 526.0)
    assert part[526, 930]
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(anchor, "Hal Saflieni Hypogeum", width, height, part, part)
    assert "no clear place for the site's name on a leader" not in caplog.text
    air = graphics.MARKER_LABEL_CLEAR
    x0, y0, x1, y1 = (int(v) for v in lay.label_box)
    assert not part[max(0, y0 - air):y1 + air, max(0, x0 - air):x1 + air].any(), lay.label_box
    assert graphics.MAP_LEADER_MIN - 0.5 <= math.dist(*lay.leader) <= graphics.MAP_LEADER_MAX + 0.5
    left, top, right, bottom = graphics.get_text_box(width, height)
    assert left <= x0 < x1 <= right and top <= y0 < y1 <= bottom
