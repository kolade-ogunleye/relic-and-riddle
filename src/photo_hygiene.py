"""Deterministic photo hygiene: caption strips printed along a photograph's edge.

Satellite and archive photographs often carry a provider caption bar ("Copernicus Sentinel data [2023],
processed by Sentinel Hub/Pierre Markuse", 2026-11-01). The vision screen in beat_images finds
these when it runs; when it is off, unavailable, or a photo is kept because a pool is short, the strip went out
on slides and covers. This check needs no model: a band along the top or bottom edge whose rows share one flat
background colour, that carries glyph-like marks, and that ends at a clear colour boundary is a caption strip and
is cropped away. Sky, sea, walls and letterboxing without marks are left alone.

picture_frame finds the picture of a scanned sheet (an engraved plate, a mounted print) inside its paper margins.
"""
from __future__ import annotations

import logging

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

MAX_STRIP = 0.08        # a strip deeper than this share of the height is not a caption bar
MIN_STRIP_PX = 8        # thinner than this at analysis scale is noise
PAD = 0.75              # share of a padding row in the strip's background colour
STOP = 0.12             # at most this share in the rows just after the strip: it stops, it does not fade
NEAR = 45.0             # RGB distance counted as the strip's background
MAX_BORDER = 3          # thin frame rows allowed before the strip (analysis scale)
MARKS = (0.02, 0.5)     # share of strip pixels away from that colour: glyphs, not texture, not empty
BOUNDARY = 30.0         # RGB distance between the strip colour and the picture beneath it
ANALYSIS_W = 600
ANALYSIS_H_MIN = 600


def _strip_depth(rgb: np.ndarray) -> int:
    """Rows (from the top of `rgb`, H x W x 3 float32) up to the end of a caption strip, 0 when there is none.

    A printed bar is a flat background with padding rows at both ends and glyph rows between (bold text in a
    JPEG takes most of a glyph row: Richat's bar measured 17-31% background there), and it stops: the row after
    its last padding row is almost none of its colour. A border of up to MAX_BORDER rows before it is cut too.
    """
    h = rgb.shape[0]
    limit = max(MIN_STRIP_PX + 1, int(h * MAX_STRIP))
    for start in range(MAX_BORDER + 1):
        bg = np.median(rgb[start:start + 3].reshape(-1, 3), axis=0)
        near = np.linalg.norm(rgb[:limit + 4] - bg, axis=2) < NEAR
        share = near.mean(axis=1)
        if share[start:start + 3].min() < 0.8:
            continue
        for end in range(start + MIN_STRIP_PX, limit):
            if share[end - 1] < PAD or share[end:end + 3].max() > STOP:
                continue
            depth = end - start
            body = share[start:end]
            pad = max(1, depth // 8)
            if body[:pad].min() < PAD or body[-pad:].min() < PAD:
                break
            marks = 1 - near[start:end].mean()
            if not (MARKS[0] <= marks <= MARKS[1]) or (body < 0.9).sum() < 2:
                break
            below = rgb[end + 1: end + 1 + max(4, depth // 2)].reshape(-1, 3)
            if np.linalg.norm(np.median(below, axis=0) - bg) < BOUNDARY:
                break
            return end
    return 0


def caption_strip(im: Image.Image) -> tuple[str, int] | None:
    """("top" | "bottom", pixels in `im`) of a caption strip printed along that edge, or None."""
    w, h = im.size
    if w < 64 or h < 64:
        return None
    # cycle 0 round 7 (panel F9): at least ANALYSIS_H_MIN rows, so a strip of ~1.5 % of a wide picture's height is
    # still MIN_STRIP_PX deep (Richat's 9930 x 5190 frame: its 112 px banner was 6.8 rows at 600 wide and passed)
    scale = min(1.0, max(ANALYSIS_W / w, ANALYSIS_H_MIN / h))
    small = im.convert("RGB").resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.BOX)
    rgb = np.asarray(small, dtype=np.float32)
    for edge, arr in (("top", rgb), ("bottom", rgb[::-1])):
        depth = _strip_depth(arr)
        if depth:
            px = min(int(h * MAX_STRIP), int(np.ceil((depth + 2) / scale)))
            return edge, px
    return None


def without_caption_strip(im: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """`im` cropped to its hero window's clean region (src/hero_window.py, cycle 0 round 7: no caption strip, printed
    banner row or panel seam inside it), and the kept box in `im`'s pixels (the whole image if none). Every hero
    crop starts here (typography.cover_crop, photo_grade.cover, clean_hero, the cards, then-and-now, callouts)."""
    from .hero_window import clean
    out, box, _ = clean(im)
    return out, box


def remap_focus(focus_box, kept_box, size) -> list | None:
    """A 0-1 focus box on the original `size` expressed on the cropped `kept_box`; None if it no longer fits."""
    w, h = size
    x0, y0, x1, y1 = kept_box
    kw, kh = x1 - x0, y1 - y0
    fx0, fy0, fx1, fy1 = focus_box
    out = [(fx0 * w - x0) / kw, (fy0 * h - y0) / kh, (fx1 * w - x0) / kw, (fy1 * h - y0) / kh]
    out = [min(1.0, max(0.0, v)) for v in out]
    return out if out[0] < out[2] and out[1] < out[3] else None


def clean_hero(source: Image.Image, focus: dict | None) -> tuple[Image.Image, dict | None]:
    """A cover's hero without its caption strip, and its reviewed focus re-expressed on the cropped picture (a
    focus that no longer fits is dropped: the cover keeps the whole-photo layout)."""
    if source.info.get("essential_full_image"):
        return source, None
    clean, box = without_caption_strip(source)
    if focus is None or box == (0, 0) + source.size:
        return clean, focus
    moved = remap_focus(focus["focus_box"], box, source.size)
    return clean, ({**focus, "focus_box": moved, "caption_strip_box": list(box)} if moved else None)


FRAME_W = 800            # long side the frame is looked for at
FRAME_NEAR = 18.0        # grey levels counted as the sheet's own tone
FRAME_NEAR_TONE = 6      # grey levels on either side counted together when even tones are compared
FRAME_EVEN = 0.4         # a patch with more than this share of one even tone may be a sheet itself, on its backing
FRAME_DEPTH = 3          # sheets looked through, one on the other
FRAME_PAPER_MIN = 130.0  # a sheet is no darker than this
FRAME_CLOSE = 0.022      # gaps in the picture's tone closed (share of the long side): a pale sky, a cloud
FRAME_AREA = (0.10, 0.92)   # the picture's share of the scan
FRAME_FILL = 0.94        # how much of its own upright rectangle the picture fills: a print, not a drawn object
FRAME_RING = 0.70        # share of sheet in the band around it, on each side (captions and signatures aside)
FRAME_BLANK = 0.12       # a row with less than this share of anything but sheet is blank: it ends the picture
FRAME_FULL = 0.5         # the picture's own first and last rows have at least this share of it: a line of text has less
FRAME_CLEAN = 0.95       # then rows with less are cut from its edges: a sliver of the sheet beside a tilted plate,
FRAME_SLIVER = 0.02      # at most this share of its height or width on each side
FRAME_TONES = 4          # even tones tried as the sheet's
FRAME_OTHER = (0.02, 4.0, 0.5)   # a second picture: at least this share of the scan, at most this many times longer
#                                  than wide, at least this much of it not sheet (text has less)
FRAME_LETTERS = (16, 150.0, 0.45)   # a line of letters across an edge: at least so many separate marks, on a ground so
#                                     light, of which at least this share is even
FOLD_WIDTH = 0.012       # half the width a fold and its shadow take (share of the long side)
FOLD_DARK = 20.0         # grey levels a fold is darker than the picture on both sides of it
FOLD_LENGTH = 0.85       # share of the picture's height or width it runs through
FRAME_KEEPS = 0.7        # share of everything on the sheet that lies in the picture (the rest: titles, captions, marks)
FRAME_INSET = 0.006      # cut inside the edge found (share of the long side): the drawn frame line


Rect = tuple[int, int, int, int]


def _trimmed(share: np.ndarray) -> tuple[int, int]:
    """[start, end) of the picture's rows (or columns) without a sliver of sheet at either end (FRAME_CLEAN), which is
    never more than FRAME_SLIVER of them: a longer pale stretch is the picture's own."""
    most, clean = round(FRAME_SLIVER * share.size), np.flatnonzero(share >= FRAME_CLEAN)
    if not clean.size:
        return 0, share.size
    start, end = int(clean[0]), int(clean[-1]) + 1
    return start if start <= most else 0, end if share.size - end <= most else share.size


def _longest(share: np.ndarray) -> tuple[int, int]:
    """[start, end) of the longest run of rows (or columns) that are not blank (`share`: how much of each is not
    sheet), from its first to its last that is mostly picture; (0, 0) when there is none."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], (share > FRAME_BLANK).astype(np.int8), [0]))))
    runs = [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    start, end = max(runs, key=lambda run: run[1] - run[0], default=(0, 0))
    kept = np.flatnonzero(share[start:end] >= FRAME_FULL)
    return (start + int(kept[0]), start + int(kept[-1]) + 1) if kept.size else (0, 0)


def _framed(grey: np.ndarray, flat: np.ndarray, paper: int, surround: bool) -> tuple[float, Rect, Rect] | None:
    """(share of the scan, the picture without slivers of sheet, the picture to its plate line) of the largest picture
    on a sheet of the tone `paper`, each rectangle (left, top, right, bottom), or None.
    `surround`: what reaches the scan's border lies round the sheet (a black backing, a colour chart) and is left out;
    a book's fold reaches it too, so both are tried."""
    import cv2
    sheet = (np.abs(grey - paper) < FRAME_NEAR) & flat
    h, w = sheet.shape
    k = max(3, round(FRAME_CLOSE * FRAME_W)) | 1
    kernel, edge = np.ones((k, k), np.uint8), {"borderType": cv2.BORDER_CONSTANT, "borderValue": 0}
    dot = np.ones((3, 3), np.uint8)
    other = cv2.morphologyEx((~sheet).astype(np.uint8), cv2.MORPH_CLOSE, dot, **edge)
    if surround:
        _n, label = cv2.connectedComponents(other, connectivity=4)
        outside = np.unique(np.concatenate((label[1], label[-2], label[:, 1], label[:, -2])))
        other[np.isin(label, outside[outside > 0])] = 0
    # what lies within a drawn frame is picture, a sky as pale as the sheet too
    cv2.drawContours(other, cv2.findContours(other, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], -1, 1, cv2.FILLED)
    other = cv2.morphologyEx(other, cv2.MORPH_OPEN, dot, **edge)
    solid = cv2.morphologyEx(other, cv2.MORPH_CLOSE, kernel, **edge)
    solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, kernel, **edge)
    band, best = max(4, round(0.012 * FRAME_W)), None
    for contour in cv2.findContours(solid, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        x, y, bw, bh = cv2.boundingRect(contour)
        if bw * bh < FRAME_AREA[0] * h * w:
            continue
        inside = other[y:y + bh, x:x + bw]
        top, bottom = _longest(inside.mean(axis=1))   # a title or caption close by had joined the patch
        if bottom <= top:
            continue
        left, right = _longest(inside[top:bottom].mean(axis=0))
        inside = inside[top:bottom, left:right]
        if inside.size == 0:
            continue
        x, y, bw, bh = x + left, y + top, right - left, bottom - top
        share = bw * bh / (h * w)
        if not FRAME_AREA[0] <= share <= FRAME_AREA[1] or solid[y:y + bh, x:x + bw].mean() < FRAME_FILL:
            continue
        sides = (sheet[max(0, y - band):y, x:x + bw], sheet[y + bh:y + bh + band, x:x + bw],
                 sheet[y:y + bh, max(0, x - band):x], sheet[y:y + bh, x + bw:x + bw + band])
        if any(min(s.shape) < 3 or s.mean() < FRAME_RING for s in sides):
            continue
        if best is None or share > best[0]:
            (above, below), (before, after) = _trimmed(inside.mean(axis=1)), _trimmed(inside.mean(axis=0))
            best = (share, (x + before, y + above, x + after, y + below), (x, y, x + bw, y + bh))
    if best is None or _another(solid, other, best[2]):
        return None
    # an old map's cartouche is a framed picture too, but the map lies all round it: most of what is on the sheet
    # must be in the picture
    left, top, right, bottom = best[2]
    return best if other[top:bottom, left:right].sum() >= FRAME_KEEPS * other.sum() else None


def _tones(grey: np.ndarray) -> np.ndarray:
    """How many of the pixels lie near each of the 256 grey levels."""
    return np.convolve(np.bincount(grey, minlength=256).astype(np.float32), np.ones(2 * FRAME_NEAR_TONE + 1), "same")


def _cuts_letters(grey: np.ndarray, cut: list[int], side: int) -> bool:
    """Whether the edge `side` (left, top, right, bottom) of `cut` runs through a line of letters: many separate dark
    marks across it on a light, even ground (FRAME_LETTERS). Hatched ground, a hill or a figure at the edge is none."""
    along = grey if side % 2 else grey.T
    start, end = (cut[0], cut[2]) if side % 2 else (cut[1], cut[3])
    rows = along[max(0, cut[side] - 1):cut[side] + 2, start:end]
    ground = float(np.median(rows))
    most, light, even = FRAME_LETTERS
    if ground < light or (np.abs(rows - ground) < FRAME_NEAR).mean() < even:
        return False
    marks = (rows < ground - FRAME_NEAR).all(axis=0).astype(np.int8)
    return int((np.diff(np.concatenate(([0], marks))) == 1).sum()) >= most


def fold_sides(im: Image.Image, area: tuple[int, int, int, int]) -> list[tuple[int, int, int, int]]:
    """`area` as one picture, or, when a book's fold runs through it (one narrow dark line from edge to edge), the two
    sides of the fold, the larger first."""
    part = im.crop(area).convert("L")
    scale = FRAME_W / max(part.size)
    small = np.asarray(part.resize((max(1, round(part.width * scale)), max(1, round(part.height * scale))),
                                   Image.BILINEAR), dtype=np.float32)
    for across in (small, small.T):
        n, reach = across.shape[1], max(6, round(FOLD_WIDTH * FRAME_W))
        for x in range(round(0.1 * n), round(0.9 * n)):
            beside = np.minimum(across[:, x - reach], across[:, x + reach])
            if (across[:, x] < beside - FOLD_DARK).mean() < FOLD_LENGTH:
                continue
            before, after = (x - reach) / n, (x + reach) / n
            left, top, right, bottom = area
            w, h = right - left, bottom - top
            sides = [(left, top, left + round(before * w), bottom), (left + round(after * w), top, right, bottom)] \
                if across is small else [(left, top, right, top + round(before * h)), (left, top + round(after * h),
                                                                                      right, bottom)]
            return sorted(sides, key=lambda s: -(s[2] - s[0]) * (s[3] - s[1]))
    return [area]


def _another(solid: np.ndarray, other: np.ndarray, whole: Rect) -> bool:
    """Whether the sheet carries a second picture beside the one at `whole` (a page of portraits, a manuscript
    with two scenes): which one is meant is not ours to say. A line or block of text or a long colour chart is none."""
    import cv2
    rest = solid.copy()
    rest[whole[1]:whole[3], whole[0]:whole[2]] = 0
    for contour in cv2.findContours(rest, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        px, py, pw, ph = cv2.boundingRect(contour)
        if (pw * ph >= FRAME_OTHER[0] * solid.size and max(pw, ph) < FRAME_OTHER[1] * min(pw, ph)
                and other[py:py + ph, px:px + pw].mean() >= FRAME_OTHER[2]):
            return True
    return False


def picture_frame(im: Image.Image, depth: int = FRAME_DEPTH) -> tuple[int, int, int, int] | None:
    """The rectangle (left, top, right, bottom; pixels) of the one picture printed or mounted on a sheet of paper,
    None when the scan is not such a sheet: an engraved plate with its title above and its caption below, a print on
    a mount with a colour chart beside it (rc97). The picture is the largest patch that is not the sheet's tone,
    fills its own upright rectangle, and has the sheet on all four sides; so it is found whole, and nothing in it is
    ever cut. A drawing with no edge of its own, a photo that reaches the scan's border, a sheet with several
    pictures, a map round its framed cartouche and an ordinary photo have none. A patch that is itself mostly one
    even tone (a sheet on a scanner's backing) is looked into for the picture on it, at most `depth` deep."""
    import cv2
    scale = FRAME_W / max(im.size)
    if scale >= 1:
        return None
    small = im.convert("L").resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.BILINEAR)
    grey = cv2.GaussianBlur(np.asarray(small, dtype=np.float32), (3, 3), 0)
    h, w = grey.shape
    flat = cv2.blur(grey * grey, (3, 3)) - cv2.blur(grey, (3, 3)) ** 2 < 36.0   # paper has no texture
    weight, best = _tones(grey[flat & (grey >= FRAME_PAPER_MIN)].astype(np.int64)), None
    for _ in range(FRAME_TONES):   # the sheet is not always the largest even tone: a sky may be
        paper = int(np.argmax(weight))
        if weight[paper] < 0.02 * h * w:
            break
        weight[max(0, paper - 12):paper + 13] = 0
        found = _framed(grey, flat, paper, surround=False) or _framed(grey, flat, paper, surround=True)
        if found is not None and (best is None or found[0] > best[0]):
            best = found
    if best is None:
        return None
    _share, clean, whole = best
    inset = round(FRAME_INSET * FRAME_W)
    cut = [clean[0] + inset, clean[1] + inset, clean[2] - inset, clean[3] - inset]
    for side in range(4):   # a title just inside the plate line: the edge goes back to that line, never through letters
        if _cuts_letters(grey, cut, side):
            cut[side] = whole[side]
            if _cuts_letters(grey, cut, side):
                return None
    area = tuple(round(v / scale) for v in cut)
    left, top, right, bottom = whole
    even = grey[top:bottom, left:right][flat[top:bottom, left:right]].astype(np.int64)
    if depth > 1 and _tones(even).max() > FRAME_EVEN * (right - left) * (bottom - top):
        inner = picture_frame(im.crop(area), depth - 1)
        if inner is not None:
            return area[0] + inner[0], area[1] + inner[1], area[0] + inner[2], area[1] + inner[3]
    return area
