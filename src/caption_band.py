"""Does a graphic's own text, mark or panel enter the band between the graphics' floor and the captions?

rc89 (production 2026-12-23, Las Medulas): the check read that band's brightness (spread over 48, mean over 85), so a
map of bright land beside a dark sea was "a graphic running into the captions" with nothing drawn there, and the
release was blocked. It is judged by what is drawn, from two independent sources:

- recorded(clip): the boxes the drawing itself keeps beside the clip (<clip>.contrast.json: every text element, the
  panel a label sits on, each essential mark: a pin, a node, a rule). They are the settled layout.
- seen(frame): rows of text read on the rendered master, at any moment of the cut: glyph-like shapes on one baseline
  (hero_window's rule) in ink that stands clear of its ground. Measured on 178 clips of the production sample and the
  development runs: drawn text 198 levels or more, coastlines, masonry and photographed handwriting 62 at most.

An element belongs above graphics.get_text_bounds' foot. An entry rises ENTRY_RISE px into place as it fades in, so
only the resting frame is held to the foot itself. A panel's margin round its text may pass it (PANEL_AIR).
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

CAPTION_STYLES = ("CapBox", "CapText")   # the caption file's caption events; any other (the AI badge) is no caption
PHOTO_KINDS = ("labels", "thennow")      # graphics that show a whole photograph where the band is
TOLERANCE = 4         # px at 1920 (1080 on 16:9): antialiasing and a round bowl's overshoot
ENTRY_RISE = 14       # px: how far under its place a graphic's line starts as it fades in (graphics' entries)
PANEL_AIR = 18        # px: a held label plate's margin round its ink (plate.label_pad: 0.35 em of a 48 px label)
INK_LEVELS = 90       # gray levels between a row's glyphs and its ground: under it, picture texture
GLYPH_MIN, GLYPH_MAX = 14, 90   # px: a row's glyph height; larger figures are the record's
CONTEXT = 150         # px above the band read with it, so a line that only dips into it is seen whole


@dataclass(frozen=True)
class Intrusion:
    """One element past the graphics' foot: "text", "mark" or "panel", its name (or words), its lowest y and the
    source that shows it ("record" or "frame")."""
    kind: str
    name: str
    bottom: int
    source: str

    def words(self) -> str:
        """The element as the review card names it."""
        if self.source == "frame" or not self.name:
            return f"a line of its {self.kind}" if self.kind == "text" else f"a {self.kind}"
        return f'"{self.name}"' if self.kind == "text" else f"the {self.kind} \"{self.name}\""


def shows_photo(clip: Path) -> bool:
    """Whether the graphic shows a whole photograph in the band (PHOTO_KINDS), whatever its draw speed."""
    return Path(clip).stem.split(".")[0].removeprefix("graphic_") in PHOTO_KINDS


def moments(start: float, end: float) -> list[float]:
    """When a cut is looked at: three moments while it builds and one at rest, clear of the crossfades either side."""
    a, b = start + 0.3, max(start + 0.3, end - 0.45)
    return [a + (b - a) * k for k in (0.25, 0.5, 0.75, 1.0)]


def _boxes(record: dict[str, Any]) -> list[tuple[str, str, Sequence[float]]]:
    out: list[tuple[str, str, Sequence[float]]] = []
    for e in record.get("elements") or []:
        name = str(e.get("text") or e.get("name") or "")
        out += [(kind, name, box) for kind, box in (("text", e.get("box")), ("panel", e.get("panel"))) if box]
    out += [("mark", str(m.get("name") or ""), m["box"]) for m in record.get("nontext") or [] if m.get("box")]
    return out


def recorded(clip: Path, floor: int, unit: float = 1.0) -> list[Intrusion]:
    """The elements the clip's own record (<clip>.contrast.json) places past `floor` ([] without a record: a clip
    drawn before it was kept); `unit`: the frame's px per design px."""
    try:
        record = json.loads(Path(f"{clip}.contrast.json").read_text(encoding="utf-8"))
        boxes = _boxes(record)
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    air = {"text": TOLERANCE, "mark": TOLERANCE, "panel": PANEL_AIR}
    return [Intrusion(kind, name, round(box[3]), "record") for kind, name, box in boxes
            if box[3] > floor + air[kind] * unit]


def seen(frame: Image.Image, floor: int, caption_top: int, unit: float = 1.0, resting: bool = True) -> list[Intrusion]:
    """The rows of text on `frame` (a full-size master frame) that reach past `floor`, above the captions."""
    import cv2
    import numpy as np

    from .hero_window import TEXT_WIDTH_CV, _baseline_runs, _run_contrast
    top = max(0, round(floor - CONTEXT * unit))
    gray = np.asarray(frame.convert("L").crop((0, top, frame.width, caption_top)), np.uint8)
    limit = floor + (TOLERANCE + (0 if resting else ENTRY_RISE)) * unit
    found = []
    for ink in (gray, 255 - gray):      # dark glyphs, then light ones
        mask = cv2.adaptiveThreshold(ink, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
                                     round(GLYPH_MAX * unit) | 1, 18)
        _n, labels, stats, _c = cv2.connectedComponentsWithStats(mask, connectivity=8)
        w, h, area = stats[1:, 2], stats[1:, 3], stats[1:, 4]
        fill = area / np.maximum(1, w * h)
        ids = 1 + np.flatnonzero((h >= GLYPH_MIN * unit) & (h <= GLYPH_MAX * unit) & (w <= 1.6 * h) & (w >= 0.12 * h)
                                 & (fill >= 0.12) & (fill <= 0.9))
        for run in _baseline_runs(stats[ids, :4].astype(float)):
            row = stats[ids[run], :4].astype(float)
            bottom = top + int((row[:, 1] + row[:, 3]).max())
            if bottom > limit and row[:, 2].std() / row[:, 2].mean() >= TEXT_WIDTH_CV \
                    and _run_contrast(ink, labels, ids[run], row) >= INK_LEVELS:
                found.append(Intrusion("text", "a line of text", bottom, "frame"))
    return found
