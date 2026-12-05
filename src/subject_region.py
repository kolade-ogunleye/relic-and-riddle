"""One subject region per photograph, and the one placement rule every overlay on a photograph follows (design-freeze
cycle 8, stream LAYOUT: subject-aware placement by construction).

The REGION is where the photograph's subject is taken to be, as a box on the whole (EXIF-turned) picture, 0-1:
  1. its reviewed box (data/cover_art_direction.json), or a derived segmentation box at or over
     photo_subject.ACCEPT (photo_subject.subject_focus, the photo system's one interface): source "reviewed" /
     "derived", confidence as recorded (1.0 for a reviewed box);
  2. else the CONSERVATIVE CENTRAL region CENTRAL, confidence 0.0 (source "central").
A salience or edge map is NOT a source. Measured on the 91 labelled objects of the subject stream's set
(docs/reviews/layout-c8-2026-12/README.md, "Region source"): choosing between two or four legal anchors by the
salience map puts the overlay on the labelled subject as often as, or more often than, taking the first anchor
(top/bottom band 0.461 vs 0.441 mean overlap, corners 0.401 vs 0.343), and a confident salience box cuts the subject
in 3 of 4 to 6 of 11 cases. The photographs' subjects sit in the middle (centre 0.51 / 0.52, std 0.07 / 0.09) and
CENTRAL is their median extent, so the low-confidence answer is never "anywhere": it keeps the middle of every
photograph free of type.

The KEEP-OUT of a surface is the region mapped through the crop the surface draws (to_output) plus what lies outside
its safe box. Each overlay kind has a short ORDERED list of legal anchors (the caller's: boxes it can draw at);
`place` takes the first anchor clear of the keep-out (subject share <= CLEAR_MAX and inside the safe box), and when
none is clear, the ONE ruled fallback of the kind (FALLBACK, written down here and recorded with the placement).

The record of a placement ({"kind", "anchor", "box", "on_subject", "clear", "fallback", "region"}) is what the
corpus measure (overlay-on-subject pixel fraction per element) reads.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Sequence

log = logging.getLogger(__name__)

VERSION = 1
SIDECAR = ".region.json"
# The conservative central region (0-1 of the whole picture): the median extent of the labelled objects' boxes
# (x0 0.16, y0 0.13, x1 0.87, y1 0.89 on 91 objects), widened to the nearest 0.01 below / above.
CENTRAL = (0.15, 0.12, 0.85, 0.88)
CLEAR_MAX = 0.02        # of an overlay's area on the region: at or under this the anchor is clear (an edge's grazing)
METHOD = "reviewed or accepted derived box, else the conservative central region"

# The one ruled fallback per overlay kind, used when no anchor is clear (recorded as the placement's `fallback`).
FALLBACK = {
    "copy_plate": "least_overlap",      # the legal band position with the least subject under it (quantised: 2 tops)
    "credit": "join_text_block",        # set inside the frame's own text block (its plate / band), under the copy
    "follow": "least_overlap",          # the legal band with the least subject under it
    "then_now": "least_overlap",        # the panel side whose plates lie least over the subject
    "masthead": "keep_anchor",          # the brand's corner stays; the crop or the photograph answers (recorded)
    "badge": "least_overlap",
    "callout": "least_overlap",
    "youtube_title": "least_overlap",
    "endscreen": "least_overlap",
}

_lock = threading.Lock()
_mem: dict[tuple, dict[str, Any]] = {}
MEM_MAX = 2048


def _key(path: Path) -> tuple | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return (str(Path(path).resolve()), st.st_size, st.st_mtime_ns)


def sidecar(path: Path) -> Path:
    return Path(str(path) + SIDECAR)


def _persist_ok(path: Path) -> bool:
    """A sidecar is written only beside a photograph of this app's own asset or cache tree (production's and
    development's own pools); a photograph read from another checkout (a review board, a test) is never written to."""
    try:
        from . import config
        p = Path(path).resolve()
        roots = [Path(config.ASSETS_DIR).resolve(), (Path(config.BASE_DIR) / "cache").resolve()]
    except Exception:
        return False
    return any(r == p or r in p.parents for r in roots)


def _write(path: Path, rec: dict[str, Any]) -> None:
    f = sidecar(path)
    fd, tmp = tempfile.mkstemp(dir=str(f.parent), prefix=f.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            json.dump(rec, out, indent=1, sort_keys=True)
        os.replace(tmp, f)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _valid(box) -> bool:
    import math
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in box)
            and 0.0 <= box[0] < box[2] <= 1.0 and 0.0 <= box[1] < box[3] <= 1.0)


def trusted(rec: dict[str, Any] | None) -> bool:
    """Whether a region record may put type over its photograph (lander ruling R2): a reviewed box or an accepted
    derived box ("reviewed only": no other producer ships, rulings on round 3 and on the re-review). The central region
    (confidence 0) never is: a surface then draws in separated zones."""
    if not rec or rec.get("source") == "central":
        return False
    if rec.get("source") not in ("reviewed", "derived", "oracle"):     # no other producer ships (round-3 ruling)
        return False
    return float(rec.get("confidence") or 0.0) > 0.0 and _valid(rec.get("box"))


def central() -> dict[str, Any]:
    return {"box": list(CENTRAL), "source": "central", "confidence": 0.0, "version": VERSION, "method": METHOD}


def region(path: Path | str | None) -> dict[str, Any]:
    """The subject region of the photograph at `path`: {"box" (0-1 on the whole EXIF-turned picture), "source",
    "confidence", "version", "method"}. Computed once per file (kept in memory per path, size and mtime; written as
    `<photo>.region.json` beside a photograph of this app's own pool). No path, or an unreadable one: CENTRAL."""
    if path is None:
        return central()
    p = Path(path)
    key = _key(p)
    if key is None:
        return central()
    with _lock:
        hit = _mem.get(key)
    if hit is not None:
        return dict(hit)
    rec: dict[str, Any] | None = None
    try:
        from .photo_subject import subject_focus
        found = subject_focus(p)
    except Exception:                                    # no art direction, no record: the central region
        found = None
    if found and _valid(found.get("focus_box")):
        src = found.get("source") or ("reviewed" if found.get("reviewed") else "derived")
        conf = 1.0 if src == "reviewed" or found.get("reviewed") else float(found.get("confidence") or 0.0)
        rec = {"box": [round(float(v), 4) for v in found["focus_box"]], "source": src, "confidence": round(conf, 3),
               "version": VERSION, "method": METHOD}
    if rec is None:
        rec = central()
    with _lock:
        if len(_mem) >= MEM_MAX:
            _mem.pop(next(iter(_mem)))
        _mem[key] = dict(rec)
    if _persist_ok(p) and rec["source"] != "oracle":
        try:
            old = json.loads(sidecar(p).read_text(encoding="utf-8")) if sidecar(p).exists() else None
            if old != rec:
                _write(p, rec)
        except (OSError, ValueError):
            pass
    return dict(rec)


def placement_focus(path: Path | str, kept=None) -> dict[str, Any] | None:
    """The subject a PLACEMENT surface (Reel and grid cover, YouTube thumbnail, the hero pick that judges the cover)
    may put type beside, in photo_subject.subject_focus's shape: the reviewed or accepted derived box, else None."""
    from .photo_subject import subject_focus
    return subject_focus(Path(path), kept)


def clear_cache() -> None:
    with _lock:
        _mem.clear()


# ---- the region on a surface
Box = tuple[float, float, float, float]

# The central region's weight: where a photograph's subject is, measured over the 91 labelled objects (the share of
# their boxes that hold a point at u = 0, 0.05 .. 1 across, v down; across symmetrised, as no side is preferred).
# Its 0.5 level is about CENTRAL. A placement on the central region is judged by the MEAN of this weight under it
# (separable: the mean over a rectangle is the product of the two means), so of two anchors both inside CENTRAL the one
# nearer the frame's edge is taken.
PRIOR_U = (0.10, 0.28, 0.43, 0.51, 0.69, 0.74, 0.80, 0.85, 0.92, 0.99, 0.99, 0.99, 0.92, 0.85, 0.80, 0.74, 0.69,
           0.51, 0.43, 0.28, 0.10)
PRIOR_V = (0.11, 0.27, 0.43, 0.54, 0.68, 0.70, 0.76, 0.81, 0.84, 0.86, 0.90, 0.92, 0.91, 0.89, 0.86, 0.80, 0.74,
           0.60, 0.49, 0.34, 0.11)


def _prior_mean(table: Sequence[float], a: float, b: float) -> float:
    """The mean of the piecewise-linear `table` (21 points over 0..1) between a and b (clipped to 0..1)."""
    a, b = max(0.0, min(1.0, a)), max(0.0, min(1.0, b))
    if b <= a:
        return 0.0
    n = len(table) - 1
    xs = [a] + [k / n for k in range(1, n) if a < k / n < b] + [b]

    def at(x: float) -> float:
        k = min(n - 1, int(x * n))
        f = x * n - k
        return table[k] * (1 - f) + table[k + 1] * f
    area = sum((at(x0) + at(x1)) / 2 * (x1 - x0) for x0, x1 in zip(xs, xs[1:]))
    return area / (b - a)


class Subject:
    """The subject region as a surface draws it: `rec` (the region record), and the map from surface px to the
    photograph (0-1 of its clean picture): `out_box` (surface px the crop fills) and `crop` (0-1 of the picture)."""

    def __init__(self, rec: dict[str, Any], out_box: Sequence[float], crop: Sequence[float] = (0.0, 0.0, 1.0, 1.0),
                 rbox: Sequence[float] | None = None):
        self.rec = rec
        self.out_box = tuple(float(v) for v in out_box)
        self.crop = tuple(float(v) for v in crop)
        self.rbox = tuple(rbox) if rbox is not None else tuple(rec["box"])   # 0-1 of the clean picture

    def _to_photo(self, box: Sequence[float]) -> Box:
        ox0, oy0, ox1, oy1 = self.out_box
        cx0, cy0, cx1, cy1 = self.crop

        def fx(x: float) -> float:
            return cx0 + (x - ox0) / max(1e-9, ox1 - ox0) * (cx1 - cx0)

        def fy(y: float) -> float:
            return cy0 + (y - oy0) / max(1e-9, oy1 - oy0) * (cy1 - cy0)
        return (fx(box[0]), fy(box[1]), fx(box[2]), fy(box[3]))

    @property
    def box(self) -> Box | None:
        """The region in surface px (clipped to the drawn box), None when the crop leaves it out."""
        return to_output(self.rbox, (1, 1), self.crop, self.out_box)

    def centered_in(self, band: Sequence[float], bounds: Sequence[float] | None = None) -> Subject:
        """Move the source window to the region's centre at the current photo scale, along y only.

        The band determines how much source fits. The window's x stays where the photo checks put it (the band is
        full width, so its x span is the crop's), unless that x window leaves out the region's centre. `bounds`
        (0-1 on the photograph: the photo-fitness crop when it moved the window off a matte or a foreign object)
        holds the window inside; else the photograph's edges do. An off-centre region keeps the largest
        intersection those limits allow (review of FZ-STORY, S2-1).
        """
        view = self._to_photo(band)
        lo = bounds if bounds is not None else (0.0, 0.0, 1.0, 1.0)

        def axis(i: int) -> tuple[float, float]:
            span = min(lo[i + 2] - lo[i], view[i + 2] - view[i])
            centre = (self.rbox[i] + self.rbox[i + 2]) / 2
            start = min(max(lo[i], centre - span / 2), lo[i + 2] - span)
            return start, start + span

        cx = (self.rbox[0] + self.rbox[2]) / 2
        x0, x1 = (view[0], view[2]) if view[0] <= cx <= view[2] else axis(0)
        y0, y1 = axis(1)
        return Subject(self.rec, band, (x0, y0, x1, y1), self.rbox)

    def contains_center(self) -> bool:
        cx, cy = (self.rbox[0] + self.rbox[2]) / 2, (self.rbox[1] + self.rbox[3]) / 2
        return self.crop[0] <= cx <= self.crop[2] and self.crop[1] <= cy <= self.crop[3]

    @property
    def weighted(self) -> bool:
        return self.rec.get("source") == "central"

    def share(self, box: Sequence[float]) -> float:
        """How much of `box` (surface px) lies on the subject: the share of its area over the region's box; on the
        central region, the mean of its weight (PRIOR_U x PRIOR_V) under it."""
        if not self.weighted:
            return on_region(box, self.box)
        # layout c8 round 5: only the part of `box` over the drawn picture (out_box) can lie on its subject (a copy on
        # the Story's ink zone, outside the photograph's open rows, lies on none of it)
        ox0, oy0, ox1, oy1 = self.out_box
        cx0, cy0 = max(box[0], ox0), max(box[1], oy0)
        cx1, cy1 = min(box[2], ox1), min(box[3], oy1)
        area = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
        if cx1 <= cx0 or cy1 <= cy0 or area <= 0:
            return 0.0
        u0, v0, u1, v1 = self._to_photo((cx0, cy0, cx1, cy1))
        return _prior_mean(PRIOR_U, u0, u1) * _prior_mean(PRIOR_V, v0, v1) * (cx1 - cx0) * (cy1 - cy0) / area


def to_output(rbox: Sequence[float], src_size: tuple[int, int], crop: Sequence[float], out_box: Sequence[float]
              ) -> Box | None:
    """The region `rbox` (0-1 of a `src_size` picture) where a surface draws the `crop` (src px) of that picture
    into `out_box` (surface px, x0 y0 x1 y1): clipped to `out_box`, None when the region is outside the crop."""
    sw, sh = src_size
    cx0, cy0, cx1, cy1 = (float(v) for v in crop)
    ox0, oy0, ox1, oy1 = (float(v) for v in out_box)
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    kx, ky = (ox1 - ox0) / (cx1 - cx0), (oy1 - oy0) / (cy1 - cy0)
    x0 = ox0 + (rbox[0] * sw - cx0) * kx
    x1 = ox0 + (rbox[2] * sw - cx0) * kx
    y0 = oy0 + (rbox[1] * sh - cy0) * ky
    y1 = oy0 + (rbox[3] * sh - cy0) * ky
    x0, y0, x1, y1 = max(x0, ox0), max(y0, oy0), min(x1, ox1), min(y1, oy1)
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def on_region(box: Sequence[float], subject: Sequence[float] | None) -> float:
    """The share of `box`'s area that lies on `subject` (both in one surface's px); 0 when there is no subject."""
    if subject is None:
        return 0.0
    w, h = max(0.0, box[2] - box[0]), max(0.0, box[3] - box[1])
    if w * h <= 0:
        return 0.0
    ix = max(0.0, min(box[2], subject[2]) - max(box[0], subject[0]))
    iy = max(0.0, min(box[3], subject[3]) - max(box[1], subject[1]))
    return ix * iy / (w * h)


def _inside(box: Sequence[float], safe: Sequence[float] | None) -> bool:
    if safe is None:
        return True
    return box[0] >= safe[0] - 0.5 and box[1] >= safe[1] - 0.5 and box[2] <= safe[2] + 0.5 and box[3] <= safe[3] + 0.5


def place(kind: str, anchors: Iterable[tuple[str, Sequence[float]]], subject: "Subject | None",
          safe: Sequence[float] | None = None) -> dict[str, Any]:
    """The placement of one overlay of `kind`: the first of its `anchors` ((name, surface px box), in the kind's
    order) clear of the keep-out (inside `safe`, and at most CLEAR_MAX of it on `subject`); else the kind's ruled
    FALLBACK: "least_overlap" takes the legal anchor with the least subject under it (the first of equals), every
    other rule returns the first legal anchor with `fallback` naming the rule, for the caller to apply."""
    rows = []
    for name, box in anchors:
        b = tuple(float(v) for v in box)
        rows.append({"anchor": name, "box": [round(v, 1) for v in b], "on_subject": share_of(subject, b),
                     "legal": _inside(b, safe)})
    if not rows:
        raise ValueError(f"no anchor for {kind}")
    legal = [r for r in rows if r["legal"]] or rows[:1]
    rule = FALLBACK.get(kind, "least_overlap")
    sb = subject.box if subject is not None else None
    out: dict[str, Any] = {"kind": kind, "tried": rows,
                           "subject": None if sb is None else [round(float(v), 1) for v in sb],
                           "region": None if subject is None else {k: subject.rec.get(k) for k in
                                                                    ("source", "confidence", "box")}}
    for r in legal:
        if r["on_subject"] <= CLEAR_MAX:
            out.update(anchor=r["anchor"], box=r["box"], on_subject=r["on_subject"], clear=True, fallback=None)
            return out
    best = min(legal, key=lambda r: r["on_subject"]) if rule == "least_overlap" else legal[0]
    out.update(anchor=best["anchor"], box=best["box"], on_subject=best["on_subject"], clear=False, fallback=rule)
    return out


def share_of(subject: "Subject | None", box: Sequence[float]) -> float:
    return round(subject.share(box), 4) if subject is not None else 0.0


def frame_region(size: tuple[int, int], out_box: Sequence[float] | None = None) -> Subject:
    """The subject of a surface drawn from a FRAME (no photograph file: a video's last or first frame): the central
    region of the frame itself."""
    out_box = tuple(out_box) if out_box is not None else (0.0, 0.0, float(size[0]), float(size[1]))
    return Subject(central(), out_box)


def frame_subject(photo: Path | str | None, size: tuple[int, int], centering: Sequence[float] = (0.5, 0.5),
                  box: Sequence[float] | None = None, out_box: Sequence[float] | None = None) -> Subject:
    """The subject region of a surface that draws `photo` filling `size` (or `out_box` of it): through the crop
    `box` (clean picture px) when the surface drew a moved crop, else ImageOps.fit's crop at `centering` of the clean
    picture. A photograph presented whole, or unreadable: the central region of the drawn box itself."""
    out_box = tuple(out_box) if out_box is not None else (0.0, 0.0, float(size[0]), float(size[1]))
    if photo is None:
        return frame_region(size, out_box)
    rec = region(photo)
    try:
        from PIL import Image, ImageOps

        from . import photo_fitness as pf
        from .image_presentation import full_image
        if full_image(Path(photo)):
            return Subject(rec, out_box) if rec["source"] != "central" else frame_region(size, out_box)
        with Image.open(photo) as im:
            whole = ImageOps.exif_transpose(im).size
        clean, kept = pf.load(Path(photo))
    except Exception:
        return frame_region(size, out_box)
    ow, oh = out_box[2] - out_box[0], out_box[3] - out_box[1]
    crop = tuple(box) if box is not None else pf.fit_box(clean.size, (round(ow), round(oh)), tuple(centering))
    cw, ch = clean.size
    rb = clean_box(rec, whole, kept)
    return Subject(rec, out_box, (crop[0] / cw, crop[1] / ch, crop[2] / cw, crop[3] / ch),
                   (rb[0] / cw, rb[1] / ch, rb[2] / cw, rb[3] / ch))


HELD_UPSCALE = 2.0      # the most a held window enlarges its picture (photo_fitness.UPSCALE_MAX)


def held_window(rbox: Sequence[float], src: tuple[int, int], out_box: Sequence[float], keep: Sequence[float],
                scale: float | None = None) -> tuple[float, float, float]:
    """The SUBJECT-HELD window of a photo zone (layout c8 review F3, by construction): the scale and the picture's
    origin on the surface, (s, tx, ty), at which the region `rbox` (clean picture px) lies WHOLE inside `keep`
    (surface px; the part of the zone clear of its fade and of the platform's reserved margins) at the largest scale
    that holds it (never past HELD_UPSCALE), centred in `keep`; moved, while the region stays held, so the picture
    covers `out_box`; where it cannot cover it (a region that needs the whole picture smaller than the zone), the
    picture is FIT, never cropped into the region, and the zone's own ground shows round it. `scale`: a surface's own
    covering scale instead (the carousel's photo zone keeps its picture size), the region then CENTRED in `keep` and
    held there as far as the picture's edges allow."""
    W, H = src
    ox0, oy0, ox1, oy1 = out_box
    kx0, ky0, kx1, ky1 = keep
    rx0, ry0, rx1, ry1 = rbox
    rw, rh = max(1.0, rx1 - rx0), max(1.0, ry1 - ry0)
    s_cover = max((ox1 - ox0) / W, (oy1 - oy0) / H)
    s = float(scale) if scale else min((kx1 - kx0) / rw, (ky1 - ky0) / rh, max(s_cover, HELD_UPSCALE))

    def axis(k0, k1, r0, r1, o0, o1, n):
        ideal = (k0 + k1) / 2 - s * (r0 + r1) / 2
        lo, hi = k1 - s * r1, k0 - s * r0                    # the region inside keep
        if lo > hi:
            lo = hi = ideal
        clo, chi = o1 - s * n, o0                            # the picture covering the zone
        a, b = max(lo, clo), min(hi, chi)
        return min(max(ideal, a), b) if a <= b else min(max(ideal, lo), hi)
    return s, axis(kx0, kx1, rx0, rx1, ox0, ox1, W), axis(ky0, ky1, ry0, ry1, oy0, oy1, H)


def held_crop(src: tuple[int, int], out_box: Sequence[float], s: float, tx: float, ty: float) -> tuple[float, ...]:
    """The held window as a Subject crop (0-1 of the clean picture; past 0..1 where the picture does not cover)."""
    W, H = src
    ox0, oy0, ox1, oy1 = out_box
    return ((ox0 - tx) / (s * W), (oy0 - ty) / (s * H), (ox1 - tx) / (s * W), (oy1 - ty) / (s * H))


def held_subject(photo: Path | str, out_box: Sequence[float], keep: Sequence[float], cover_to=None):
    """(Subject, (s, tx, ty), clean picture) of `photo` drawn subject-held in `out_box` (held_window), or None for a
    photograph presented whole or unreadable."""
    try:
        from PIL import Image, ImageOps

        from . import photo_fitness as pf
        from .image_presentation import full_image
        if full_image(Path(photo)):
            return None
        rec = region(photo)
        with Image.open(photo) as im:
            whole = ImageOps.exif_transpose(im).size
        clean, kept = pf.load(Path(photo))
    except Exception:  # noqa: BLE001
        return None
    rb = clean_box(rec, whole, kept)
    sc = None
    if cover_to is not None:     # the covering scale of a (w, h) box: the surface's own picture size
        sc = max(cover_to[0] / clean.size[0], cover_to[1] / clean.size[1])
    st = held_window(rb, clean.size, out_box, keep, sc)
    cw, ch = clean.size
    return (Subject(rec, out_box, held_crop(clean.size, out_box, *st), (rb[0] / cw, rb[1] / ch, rb[2] / cw, rb[3] / ch)),
            st, clean)


def held_visible(held, keep: Sequence[float]) -> float:
    """The share (0-1) of the subject region that a held window (held_subject's result) leaves visible inside `keep`
    (surface px): the region's whole box on the surface at the window's scale and origin, unclipped by the crop,
    against its part inside `keep` and inside the drawn picture. 0.0 for no window or an empty region. Captype c8 M2-a:
    what a photo zone's constructions are ranked on first (a crop that cuts the region loses, whatever area it fills)."""
    if held is None:
        return 0.0
    subj, (s, tx, ty), clean = held
    W, H = clean.size
    r = subj.rbox
    x0, y0, x1, y1 = tx + s * r[0] * W, ty + s * r[1] * H, tx + s * r[2] * W, ty + s * r[3] * H
    whole = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if whole <= 0:
        return 0.0
    ox0, oy0, ox1, oy1 = subj.out_box
    cx0, cy0 = max(x0, keep[0], ox0, tx), max(y0, keep[1], oy0, ty)
    cx1, cy1 = min(x1, keep[2], ox1, tx + s * W), min(y1, keep[3], oy1, ty + s * H)
    return max(0.0, cx1 - cx0) * max(0.0, cy1 - cy0) / whole


def held_paste(canvas, clean, out_box: Sequence[float], st: tuple[float, float, float]):
    """Draw the held window of `clean` into `out_box` of `canvas` (RGB, its ground already laid): one Lanczos
    resample of the part of the picture the zone shows."""
    from PIL import Image
    s, tx, ty = st
    W, H = clean.size
    ox0, oy0, ox1, oy1 = (int(round(v)) for v in out_box)
    px0, py0 = max(0.0, (ox0 - tx) / s), max(0.0, (oy0 - ty) / s)
    px1, py1 = min(float(W), (ox1 - tx) / s), min(float(H), (oy1 - ty) / s)
    if px1 <= px0 or py1 <= py0:
        return canvas
    dx0, dy0 = int(round(tx + px0 * s)), int(round(ty + py0 * s))
    dx1, dy1 = int(round(tx + px1 * s)), int(round(ty + py1 * s))
    dx0, dy0, dx1, dy1 = max(dx0, ox0), max(dy0, oy0), min(dx1, ox1), min(dy1, oy1)
    if dx1 <= dx0 or dy1 <= dy0:
        return canvas
    pic = clean.convert("RGB").resize((dx1 - dx0, dy1 - dy0), Image.Resampling.LANCZOS, box=(px0, py0, px1, py1))
    canvas.paste(pic, (dx0, dy0))
    return canvas


def clean_box(rec: dict[str, Any], whole: tuple[int, int], kept: Sequence[int] | None) -> list[float]:
    """The region's box in the photograph's CLEAN picture px (photo_fitness.load: the whole file less a caption
    strip, `kept` being the clean region's box in the whole file)."""
    W, H = whole
    kx, ky = (kept[0], kept[1]) if kept else (0, 0)
    b = rec["box"]
    return [b[0] * W - kx, b[1] * H - ky, b[2] * W - kx, b[3] * H - ky]


# ---- the panel's layout record (panel instrument ruling V1, 2026-12-01)
TEXT_NAMES = ("heading", "body", "kicker", "share", "stat", "title_1", "title_2", "title", "reel_pointer", "poll",
              "photo_credit", "header_brand", "credit", "unit", "qualifier")


def layout_record(subject: "Subject | None", canvas: Sequence[int], elements: Iterable[dict],
                  photo: Path | str | None = None, note: str | None = None,
                  clip: Sequence[float] | None = None, ground: str | None = None,
                  plates: Iterable[Sequence[float]] = ()) -> dict[str, Any]:
    """surfaces.json layout_records[<case>] (tools/panel_measures.py, ruling V1): the subject box in canvas px with its
    source, the drawn text boxes, and the photo-to-canvas window (`photo`: the file, the canvas box the crop fills and
    the crop as 0-1 of the clean picture), so a reviewed box can be mapped onto the canvas. `ground`: a surface drawn
    on a video FRAME (no photograph file: an end screen, a bridge, a card on a scene's still) names it ("last_frame"),
    its subject being the frame's central region (frame_region); `plates`: drawn plate boxes beside the text."""
    sb = subject.box if subject is not None else None
    if sb is not None and clip is not None:   # only the part of the window the photograph is drawn in
        sb = (max(sb[0], clip[0]), max(sb[1], clip[1]), min(sb[2], clip[2]), min(sb[3], clip[3]))
        sb = sb if sb[2] > sb[0] and sb[3] > sb[1] else None
    rec: dict[str, Any] = {
        "canvas": [int(v) for v in canvas],
        "subject_box": None if sb is None else [round(float(v), 1) for v in sb],
        "subject_source": None if subject is None else subject.rec.get("source"),
        "subject_confidence": None if subject is None else subject.rec.get("confidence"),
        "text_boxes": [[round(float(v), 1) for v in e["box"]] for e in elements
                       if e.get("name") in TEXT_NAMES and e.get("box")],
        "plate_boxes": [[round(float(v), 1) for v in b] for b in plates], "face_boxes": [],
        "photo": ({"file": Path(str(photo)).name, "out_box": [round(v, 1) for v in subject.out_box],
                   "crop": [round(v, 4) for v in subject.crop]} if (photo is not None and subject is not None)
                  else ({"file": ground, "out_box": [round(v, 1) for v in subject.out_box], "crop": [0, 0, 1, 1],
                         "ground": ground} if (ground and subject is not None) else (photo is not None))),
    }
    if note:
        rec["note"] = note
    return rec
