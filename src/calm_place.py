"""Where on a picture a graphic's words stand: the calmest of a few allowed places (rc92, graphics redesign).

Every title used to start at the same height (25 of 27 between y 299 and 306), over whatever the picture held there.
A graphic now offers up to three places and the words take the one whose ground has the least going on: fine detail
(edges a letter's own edge competes with), then uneven light. The first place offered is the designed one and keeps the
words unless another is calmer by MARGIN, so a small difference never moves a title.
"""
from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np
from PIL import Image

DOWN = 4            # the ground is read at 1/DOWN: grain and compression are no detail
MARGIN = 0.08       # a later place is taken only where it is calmer than the best before it by this share
LIGHT_WEIGHT = 0.5  # uneven light against fine detail


def unrest(ground: Image.Image, box: Sequence[float]) -> float:
    """How much goes on in `box` (frame px) of `ground`: its mean edge strength and LIGHT_WEIGHT of its light's
    spread, both in luma steps of 255."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    x0, y0 = max(0, x0), max(0, y0)
    crop = ground.crop((x0, y0, max(x0 + DOWN, min(ground.width, x1)), max(y0 + DOWN, min(ground.height, y1))))
    small = crop.convert("L").resize((max(3, crop.width // DOWN), max(3, crop.height // DOWN)), Image.Resampling.BOX)
    luma = np.asarray(small, np.float32)
    edges = cv2.magnitude(*(cv2.Sobel(luma, cv2.CV_32F, dx, dy, scale=0.125) for dx, dy in ((1, 0), (0, 1))))
    return float(edges.mean()) + LIGHT_WEIGHT * float(luma.std()) / 4


def calmest(ground: Image.Image, boxes: Sequence[Sequence[float]], hides: Sequence[float] = ()
            ) -> tuple[int, list[float]]:
    """(the index of the box the words take, each box's unrest). `hides`: a cost of each place beside its ground's
    unrest, for what the words would cover there."""
    scores = [unrest(ground, b) + (hides[k] if hides else 0.0) for k, b in enumerate(boxes)]
    best = 0
    for k, score in enumerate(scores[1:], start=1):
        if score < scores[best] * (1 - MARGIN):
            best = k
    return best, [round(s, 2) for s in scores]
