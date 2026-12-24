"""Text and sprites that move, placed at a fraction of a pixel (rc90 motion).

One rule for every animated graphic: a moving word is its RESTING pixels under one floating-point transform. Asking for
a new font size each frame, placing a line at a rounded rise, or copying a map name to a rounded map point makes words
tick a pixel at a time and tremble against what they stand on. Here the resting mask (the glyphs exactly as the plate
draws them at rest) is resampled instead: Mask.at(Move) gives it scaled and shifted by any fraction.

How the pixels stay crisp: a 1x glyph mask shifted by half a pixel loses a quarter of its edge contrast whatever the
kernel, and the loss comes and goes as the fraction changes (it shimmers). So the mask's edges are first rebuilt at SS
times the size (its coverage, enlarged and steepened by GAIN), moved there, and averaged back down. What the rebuilt
mask cannot say (`rest`, the resting mask less the rebuilt one averaged down) is moved with it at 1x and added, so a
Move of nothing returns the resting mask to the byte, and the hand-over from the last moving frame to the resting plate
has no step in place, height or weight. Soft layers (a halo, a shadow, a plate's fill) are moved at 1x: they have no
edge to lose.

Coordinates are continuous: pixel i covers [i, i + 1).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import cv2
import numpy as np
from PIL import Image

SS = 4                 # the edges are rebuilt at this many times the resting mask's size
GAIN = 4.0             # how much the enlarged coverage is steepened (an edge is a pixel wide at 1x)
STILL = 1 / 256        # px: a shift under this is no move (the resting plate itself is drawn)


@dataclass(frozen=True)
class Move:
    """A scale about `pivot` (frame px), then a shift by (`dx`, `dy`) px. The default is no move."""
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0
    pivot: tuple[float, float] = (0.0, 0.0)

    @property
    def still(self) -> bool:
        return abs(self.dx) < STILL and abs(self.dy) < STILL and abs(self.scale - 1.0) < 1e-5

    def point(self, x: float, y: float) -> tuple[float, float]:
        """Where the frame point (`x`, `y`) goes."""
        px, py = self.pivot
        return px + (x - px) * self.scale + self.dx, py + (y - py) * self.scale + self.dy

    def box(self, box: Sequence[float]) -> tuple[float, float, float, float]:
        """`box` (x0, y0, x1, y1) moved, its corners unrounded."""
        return (*self.point(box[0], box[1]), *self.point(box[2], box[3]))


def _matrix(origin: tuple[float, float], out: tuple[int, int], move: Move, ss: int) -> Any:
    """cv2's forward matrix (source index to output index, both at `ss` x) for a mask at `origin` drawn at `out`."""
    s, half = move.scale, 0.5
    tx, ty = move.point(*origin)
    return np.array([[s, 0.0, ss * (tx - out[0]) + half * s - half],
                     [0.0, s, ss * (ty - out[1]) + half * s - half]], np.float64)


def _window(origin: tuple[float, float], shape: Sequence[int], move: Move) -> tuple[int, int, int, int]:
    """The whole-pixel output box (x, y, w, h) that holds a mask of `shape` at `origin` once moved."""
    x0, y0, x1, y1 = move.box((origin[0], origin[1], origin[0] + shape[1], origin[1] + shape[0]))
    left, top = math.floor(x0), math.floor(y0)
    return left, top, max(1, math.ceil(x1) - left), max(1, math.ceil(y1) - top)


class Mask:
    """A resting coverage mask (uint8, its top-left at `origin` on the frame) that can be drawn moved. `soft`: a
    blurred layer, moved at 1x."""

    def __init__(self, mask: Any, origin: tuple[float, float] = (0, 0), soft: bool = False) -> None:
        full = np.asarray(mask, np.uint8)
        x, y, w, h = cv2.boundingRect(full)
        pad = 2                                         # what the resampling reads past the ink
        x0, y0 = max(0, x - pad), max(0, y - pad)
        ink = full[y0:y + h + pad, x0:x + w + pad]
        self.mask = np.pad(ink, ((pad - (y - y0), max(0, pad - (full.shape[0] - y - h))),
                                 (pad - (x - x0), max(0, pad - (full.shape[1] - x - w))))) if w else full[:1, :1]
        self.origin = (float(origin[0]) + x - pad, float(origin[1]) + y - pad) if w else (float(origin[0]),
                                                                                          float(origin[1]))
        self.soft = bool(soft)

    @cached_property
    def _edges(self) -> tuple[Any, Any]:
        """(the mask's edges rebuilt at SS times its size, what is left of the mask beside them at 1x)."""
        big = cv2.resize(self.mask.astype(np.float32), None, fx=SS, fy=SS, interpolation=cv2.INTER_CUBIC)
        fine = np.clip(np.rint((big - 127.5) * GAIN + 127.5), 0, 255).astype(np.uint8)
        h, w = self.mask.shape
        return fine, self.mask.astype(np.int16) - cv2.resize(fine, (w, h), interpolation=cv2.INTER_AREA)

    def at(self, move: Move) -> tuple[Any, tuple[int, int]]:
        """(the moved mask as uint8, the frame pixel its top-left is drawn at)."""
        x, y, w, h = _window(self.origin, self.mask.shape, move)
        if self.soft:
            return cv2.warpAffine(self.mask, _matrix(self.origin, (x, y), move, 1), (w, h),
                                  flags=cv2.INTER_LINEAR), (x, y)
        edges, rest = self._edges
        fine = cv2.warpAffine(edges, _matrix(self.origin, (x, y), move, SS), (w * SS, h * SS),
                              flags=cv2.INTER_LINEAR)
        out = cv2.resize(fine, (w, h), interpolation=cv2.INTER_AREA).astype(np.int16)
        out += cv2.warpAffine(rest, _matrix(self.origin, (x, y), move, 1), (w, h), flags=cv2.INTER_LINEAR)
        return np.clip(out, 0, 255).astype(np.uint8), (x, y)


def lay(im: Image.Image, colour: Sequence[int], mask: Any, at: tuple[int, int], alpha: float = 1.0) -> None:
    """`colour` laid on `im` (changed in place) through `mask` (uint8) at whole pixel `at`, faded by `alpha`."""
    if alpha <= 0:
        return
    if alpha < 1.0:
        mask = np.rint(mask.astype(np.float32) * float(alpha)).astype(np.uint8)
    h, w = mask.shape
    x, y = at
    if x >= im.width or y >= im.height or x + w <= 0 or y + h <= 0:
        return
    ink = tuple(int(v) for v in colour[:3])
    m = Image.fromarray(mask)
    if im.mode == "RGBA":     # onto a layer that may itself be transparent: composited, never replaced
        cx, cy = max(0, x), max(0, y)
        region = im.crop((cx, cy, min(im.width, x + w), min(im.height, y + h)))
        over = Image.new("RGBA", region.size, (*ink, 0))
        over.putalpha(m.crop((cx - x, cy - y, cx - x + region.width, cy - y + region.height)))
        im.paste(Image.alpha_composite(region, over), (cx, cy))
        return
    im.paste(ink, (x, y, x + w, y + h), m)


def mix(a: Sequence[int], b: Sequence[int], f: float) -> tuple[int, int, int]:
    """The colour a share `f` of the way from `a` to `b`."""
    r, g, b_ = (round(p + (q - p) * f) for p, q in zip(a[:3], b[:3], strict=True))
    return r, g, b_
