"""OpenType inspection and one shaped glyph run for measured, tracked and featured text (QF-21).

fontTools reads what a bundled face really carries (its cmap coverage, layout features, variation axes, vertical
metrics and the names libass matches); uharfbuzz shapes a run once, with the face's GPOS kerning and the requested
OpenType features, so a tracked line is measured and drawn from the same glyph positions. Pillow (raqm) still
rasterises the bundled outlines.

The API takes the face per call (a FreeTypeFont from typography.get_font): a caller that sets a field in a fallback
face (QF-94) passes that face, and its coverage comes from inspect_font(face.path).coverage.

Fallback faces (QF-94): a field (one string a design draws) that its face cannot map whole is never drawn with a
letter missing. field_face() sets the whole field in the first bundled fallback face that maps every character of
it, at the weight, width and cap height measured to match the face it stands in for; when no bundled face maps them
it raises GlyphRefused, whose reason the run's glyph ledger (glyph_faces.jsonl) carries to the review card. Every
fallback and refusal is logged and recorded once per run. Nothing here names a face: the brand face lists its
fallbacks (typography.get_font), so a changed brand face (QF-87) keeps the mechanism.
"""

import io
import json
import logging
import math
import sys
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
from PIL import Image, ImageDraw, ImageFont

from .refusal import LayoutError

log = logging.getLogger(__name__)

# Graphic text (Pillow) is set with the face's kerning, and with its case-sensitive forms when the run has no
# lower-case letter. `case` raises hyphens, dashes, brackets, the middle dot and guillemets to the capitals'
# centre (OpenType feature registry: "shifts various punctuation marks up to a position that works better with
# all-capital sequences or sets of lining figures"); on a run with lower case they belong at the x-height, so
# a mixed-case line keeps its default forms. Builder decision for QF-21 (review section 9 asks for
# ["kern","case"] by default; the caps condition is the registry's own scope for the feature).
KERN = ("kern",)
CAPS_FEATURES = ("kern", "case")
FIGURE_FEATURES = (*CAPS_FEATURES, "tnum", "lnum")   # figures that must hold their cell (a column, a changing value)
# libass as the captions use it: the ASS header sets no "Kerning: yes", so it shapes without `kern`; it never asks
# for `case`; and it draws no optional ligatures at any Spacing: measured on libass's own pixels, an fi run and an
# fl run in the 16:9 CapText style (Montserrat Bold, Spacing 0) draw the same width, while the face's fi ligature is
# 3/1000 em wider than f + i and its fl ligature 1/1000 em narrower (tests/test_qf21_opentype.py).
LIBASS_FEATURES = ("-kern", "-liga", "-clig")
_GLYPH_CODEPOINT = 0xF0000


def default_features(text) -> tuple[str, ...]:
    """The features a graphic run is set with when its caller names none: kerning, plus `case` when `text` has
    no lower-case letter (all capitals, figures, punctuation)."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("latin-1")
    return KERN if any(ch.islower() for ch in text) else CAPS_FEATURES


def resolve_features(text, features) -> tuple[str, ...]:
    """`features` as given, or default_features(text) when None."""
    return default_features(text) if features is None else tuple(features)


class FeaturedFont(ImageFont.FreeTypeFont):
    """A FreeTypeFont whose measures and masks use default_features(text) when the caller names no features, so
    an untracked line drawn with ImageDraw.text is set, measured and boxed with the same OpenType features as a
    tracked run (draw_run) and a plate's mask. A caller's explicit `features` list wins.

    A string this face cannot map whole is measured and drawn in its field_face (QF-94): never a missing-glyph box,
    never a dropped letter, and GlyphRefused when no bundled face maps it."""

    def _span_widen(self, text, features) -> float:
        """The px a figure span's dash spacing adds to `text` (span_extra_px each side of each span dash), less the
        px a data label's unit spaces give back (unit_narrow_px: freeze cycle 8, the data.unit_gap token drawn)."""
        if not isinstance(text, str):
            return 0.0
        narrow = unit_narrow_px(self, text, features)
        if SPAN_DASH not in text:
            return -narrow
        return 2 * span_extra_px(self, text, features) * len(span_dashes(text)) - narrow

    def getlength(self, text, mode="", direction=None, features=None, language=None):
        face = field_face(text, self)
        if face is not self:
            return face.getlength(text, mode, direction, features, language)
        return (super().getlength(text, mode, direction, list(resolve_features(text, features)), language)
                + self._span_widen(text, features))

    def getbbox(self, text, mode="", direction=None, features=None, language=None, stroke_width=0, anchor=None):
        face = field_face(text, self)
        if face is not self:
            return face.getbbox(text, mode, direction, features, language, stroke_width, anchor)
        box = super().getbbox(text, mode, direction, list(resolve_features(text, features)), language,
                              stroke_width, anchor)
        widen = self._span_widen(text, features)
        if not widen:
            return box
        shift = {"m": widen / 2, "r": widen}.get((anchor or "la")[0], 0.0)   # the anchor's share of the extra
        return (round(box[0] - shift), box[1], round(box[2] + widen - shift), box[3])

    def _span_mask(self, text, mode, features, stroke_width, anchor, start):
        """getmask2 for a figure span with its dash spacing: each glyph shaping placed, rasterised as draw_run
        draws a spaced run, into one mask (Pillow's own layout cannot open the dash)."""
        features = resolve_features(text, features)
        run = shape(text, self, 0, features)
        pad = math.ceil(raster_px(self)) * 2 + 2 * int(stroke_width or 0)
        sx, sy = start or (0.0, 0.0)
        canvas = Image.new("L", (math.ceil(run.advance) + 2 * pad, 2 * pad), 0)
        placed, raster = _placed_glyphs(run, (pad + sx, pad + sy), text, self, anchor or "la", features)
        draw = ImageDraw.Draw(canvas)
        for position, char, raster_font in placed:
            draw.text(position, char, font=raster_font, fill=255, anchor="ls", stroke_width=stroke_width,
                      features=raster)
        box = canvas.getbbox() or (pad, pad, pad + 1, pad + 1)
        out = canvas.crop(box)
        if mode == "1":
            out = out.point(lambda v: 255 if v >= 128 else 0).convert("1")
        return out.im, (box[0] - pad, box[1] - pad)

    def getmask(self, text, mode="", direction=None, features=None, language=None, stroke_width=0, anchor=None,
                ink=0, start=None):
        face = field_face(text, self)
        if face is not self:
            return face.getmask(text, mode, direction, features, language, stroke_width, anchor, ink, start)
        return super().getmask(text, mode, direction, list(resolve_features(text, features)), language,
                               stroke_width, anchor, ink, start)

    def getmask2(self, text, mode="", direction=None, features=None, language=None, stroke_width=0, anchor=None,
                 ink=0, start=None, *args, **kwargs):
        got = self._getmask2(text, mode, direction, features, language, stroke_width, anchor, ink, start,
                             *args, **kwargs)
        if getattr(_DRAWS, "on", False) and isinstance(text, str) and text.strip() and not stroke_width:
            _record_draw(self, text, got)
        return got

    def _getmask2(self, text, mode="", direction=None, features=None, language=None, stroke_width=0, anchor=None,
                  ink=0, start=None, *args, **kwargs):
        role = getattr(self, "_rr_role", None)
        if role is not None:   # freeze cycle 8 (captype item 2): a role's font is checked at every draw
            from .brand_system import check_type
            check_type(role[0], role[1], self.size, role[2], surface=role[4], declared=role[3])
        face = field_face(text, self)
        if face is not self:
            return face.getmask2(text, mode, direction, features, language, stroke_width, anchor, ink, start,
                                 *args, **kwargs)
        if mode in ("", "L", "1") and not direction and (self._span_widen(text, features)
                                                         or unit_narrow_px(self, text, features)):
            return self._span_mask(text, mode, features, stroke_width, anchor, start)
        return super().getmask2(text, mode, direction, list(resolve_features(text, features)), language,
                                stroke_width, anchor, ink, start, *args, **kwargs)


# Freeze cycle 8 (captype; lander ruling V1, PANEL-INSTRUMENT-2026-12-01): the renderer's own record of what it drew, so
# the panel measures TY2 (line ends) and TY4 (data-label word space) instead of judging them. Off unless a caller opens
# draw_records(); every still surface rasterises its text here (FeaturedFont.getmask2), so one hook records every line
# drawn: its text, its role (role_font) or face and size, and for a data-face label its measured word space.
_DRAWS = threading.local()


@contextmanager
def draw_records():
    """Collect the text lines drawn inside the block: yields the list, each {"text", "role", "face", "px",
    "data_label": {text, word_space_px, cap_px, word_space_cap} | None}. A record only: nothing drawn changes."""
    was_on, was = getattr(_DRAWS, "on", False), getattr(_DRAWS, "rows", None)
    _DRAWS.on, _DRAWS.rows = True, []
    try:
        yield _DRAWS.rows
    finally:
        _DRAWS.on, _DRAWS.rows = was_on, was


def _record_draw(font, text: str, got) -> None:
    rows = getattr(_DRAWS, "rows", None)
    if rows is None:
        return
    asked = brand_font(font)   # a fallback face (QF-94) draws for the font its field asked for, and keeps its role
    role = getattr(font, "_rr_role", None) or getattr(asked, "_rr_role", None)
    row = {"text": text, "role": role[0] if role else (getattr(font, "_rr_tag", None) or getattr(asked, "_rr_tag", None)),
           "face": str(getattr(font, "_rr_family", "") or ""),
           "px": round(float(getattr(font, "size", 0) or 0), 2), "data_label": None,
           **_draw_context(), "token_role": tuple(role[:4]) if role else None}
    try:
        if data_face(font) and unit_spaces(text):
            row["data_label"] = _data_label_space(font, text, got)
    except Exception:  # noqa: BLE001  a record only: a measure that fails records nothing
        row["data_label"] = None
    if not rows or rows[-1]["text"] != text or rows[-1]["px"] != row["px"]:   # a halo or shadow pass draws it again
        rows.append(row)


def _draw_context():
    """Round 7 (lander ruling F5): the canvas a recorded draw lands on, its colour where one is passed and its site.
    The canvas is the image of the OUTERMOST ImageDraw.text in the stack (a run rasterised on a scratch mask inside
    a draw lands on the draw's own image), (w, h); the fill is that call's, an RGB(A) tuple or None; the site is the
    innermost src module frame ("module:function"). A record only, read from the stack while records are open."""
    canvas = fill = site = None
    context = {}
    f = sys._getframe(2)
    while f is not None:
        code = f.f_code
        if code.co_name == "text" and code.co_filename.endswith("ImageDraw.py") and "self" in f.f_locals:
            loc = f.f_locals
            im = getattr(loc["self"], "im", None)
            if im is not None:
                canvas = tuple(int(v) for v in im.size)
            got = loc.get("fill")
            fill = tuple(int(v) for v in got[:4]) if isinstance(got, (tuple, list)) else got
        elif site is None and Path(code.co_filename).parent.name == "src" and Path(code.co_filename).stem not in (
                "font_engine", "typography"):
            site = f"{Path(code.co_filename).stem}:{code.co_name}"
        # A masthead planner can draw on either the output or a disposable palette-validation frame.
        module = f.f_globals.get("__name__")
        if module == "src.masthead" and code.co_name in ("palette_problems", "_light_full_lift"):
            context["masthead_validation"] = True
        # The camera crops this rectangle from the relief base to fill the output at rest. Its width lets the
        # register check the base name's actual px against the close-up token, independently of its font.
        if module == "src.graphics" and site == "graphics:_place_name" and code.co_name == "relief_base":
            view = f.f_locals["final_view"]
            if view is not None:
                context["relief_view_width"] = view[2] - view[0]
        f = f.f_back
    return {"canvas": canvas, "fill": fill, "site": site, **context}


def _record_run_label(text: str, font, placed, raster_features) -> None:
    """draw_run's glyph path (a data label whose unit space is closed): the widest gap between consecutive glyph INK
    boxes is its figure-to-unit space, over the face's cap height."""
    rows = getattr(_DRAWS, "rows", None)
    xs = []
    for position, char, raster_font in placed:
        mask, (ox, _) = raster_font.getmask2(char, anchor="ls", features=raster_features)
        bb = mask.getbbox()
        if bb:
            xs.append((position[0] + ox + bb[0], position[0] + ox + bb[2]))
    xs.sort()
    if rows is None or len(xs) < 2:
        return
    gap = max(max(0, b0 - a1) for (_, a1), (b0, _) in zip(xs, xs[1:]))
    box = font.getbbox("H")
    cap = float(box[3] - box[1]) or 1.0
    # maptokens c8 (the judge's frame record): the run's record carries its font's role, its canvas and its site as
    # _record_draw's do (it was role None and no site or canvas: the registry's 188 untagged draws, the maps' scale
    # bar figures drawn through draw_run's glyph path)
    asked = brand_font(font)
    role = getattr(font, "_rr_role", None) or getattr(asked, "_rr_role", None)
    rows.append({"text": text, "role": role[0] if role else (getattr(font, "_rr_tag", None) or
                                                             getattr(asked, "_rr_tag", None)),
                 "face": str(getattr(font, "_rr_family", "") or ""),
                 "px": round(float(getattr(font, "size", 0) or 0), 2), **_draw_context(),
                 "token_role": tuple(role[:4]) if role else None,
                 "data_label": {"text": text, "word_space_px": round(float(gap), 2), "cap_px": round(cap, 2),
                                "word_space_cap": round(gap / cap, 3)}})


def _data_label_space(font, text: str, got) -> dict | None:
    """The drawn ink gap between a data label's figure and its unit (the widest blank column run inside the mask
    that holds a unit space), over the face's cap height."""
    from PIL import Image
    mask = got[0] if isinstance(got, tuple) else got
    im = Image.Image()._new(mask)
    w, h = im.size
    if not w or not h:
        return None
    px = im.load()
    ink = [any(px[x, y] > 64 for y in range(h)) for x in range(w)]
    runs, x = [], 0
    while x < w:
        if not ink[x]:
            a = x
            while x < w and not ink[x]:
                x += 1
            if a > 0 and x < w:
                runs.append(x - a)
        x += 1
    if not runs:
        return None
    box = font.getbbox("H")
    cap = float(box[3] - box[1]) or 1.0
    gap = float(max(runs))
    return {"text": text, "word_space_px": round(gap, 2), "cap_px": round(cap, 2), "word_space_cap": round(gap / cap, 3)}


@dataclass(frozen=True)
class FontInfo:
    """What a font file carries, read from its tables."""
    coverage: frozenset[int]                             # code points the cmap maps to a real glyph (not .notdef)
    features: frozenset[str]                             # GSUB and GPOS feature tags
    axes: tuple[tuple[str, float, float, float], ...]    # (tag, min, default, max) per variation axis
    names: frozenset[str]                                # name IDs 1, 4 and 6, lower-cased (what libass matches)
    weight: int                                          # OS/2 usWeightClass of the default instance
    metrics: tuple[int, int, int]                        # (unitsPerEm, usWinAscent, usWinDescent)


@lru_cache(maxsize=32)
def inspect_font(path: str) -> FontInfo:
    """The font file's cmap coverage, layout features, axis bounds and the metadata libass reads."""
    with TTFont(path, lazy=True) as font:
        cmap = font.getBestCmap() or {}
        coverage = frozenset(cp for cp, glyph in cmap.items() if glyph != ".notdef")
        features = frozenset(
            record.FeatureTag
            for tag in ("GSUB", "GPOS") if tag in font
            for record in getattr(font[tag].table.FeatureList, "FeatureRecord", ()))
        axes = tuple((axis.axisTag, axis.minValue, axis.defaultValue, axis.maxValue)
                     for axis in font["fvar"].axes) if "fvar" in font else ()
        names = frozenset(record.toUnicode().strip().lower() for record in font["name"].names
                          if record.nameID in (1, 4, 6))
        os2 = font["OS/2"]
        return FontInfo(coverage, features, axes, names, os2.usWeightClass,
                        (font["head"].unitsPerEm, os2.usWinAscent, os2.usWinDescent))


def _ignorable(ch: str) -> bool:
    """White space and the invisible format characters (soft hyphen, joiners, direction marks, variation
    selectors): HarfBuzz draws them as nothing when a face does not map them, so they need no glyph."""
    return ch.isspace() or unicodedata.category(ch) == "Cf" or 0xFE00 <= ord(ch) <= 0xFE0F


@lru_cache(maxsize=64)
def _covers_ascii(path: str) -> bool:
    coverage = inspect_font(path).coverage
    return all(cp in coverage for cp in range(0x20, 0x7F))


def _missing(path: str, text: str) -> str:
    if text.isascii() and _covers_ascii(path):     # the common case, on every measure: no lookup
        return ""
    return _missing_any(path, text)


@lru_cache(maxsize=65536)
def _missing_any(path: str, text: str) -> str:
    coverage = inspect_font(path).coverage
    # canonically composed first: HarfBuzz composes a base and its mark into the face's precomposed letter
    nfc = unicodedata.normalize("NFC", text)
    return "".join(dict.fromkeys(ch for ch in nfc if ord(ch) not in coverage and not _ignorable(ch)))


def missing_glyphs(text: str, font) -> str:
    """The characters of `text` (white space and invisible format characters aside, read in composed form) that
    `font`'s cmap does not map: what a fallback face must supply, or the reason a field cannot be set in this
    face."""
    return _missing(str(font.path), text)


# ------------------------------------------------------------------ fallback faces (QF-94)
REFERENCE = "HAMBURGEFONSTIV"     # the capitals a face's width and colour are measured on
_PROBE_PX = 200


def scripts_of(chars: str) -> list[str]:
    """The Unicode scripts (the first word of each character's name: Greek, Cyrillic, Arabic...) of `chars`; a
    pictographic symbol is "emoji" (its name's first word, "Fire", says nothing of its script)."""
    names = ("emoji" if _pictograph(ch) else unicodedata.name(ch, f"U+{ord(ch):04X}").split(" ")[0] for ch in chars)
    return sorted({n if len(n) <= 3 or n == "emoji" else n.title() for n in names})


def _pictograph(ch: str) -> bool:
    cp = ord(ch)
    return unicodedata.category(ch) == "So" and (cp >= 0x1F000 or 0x2600 <= cp <= 0x27BF)


class GlyphRefused(LayoutError):   # cycle 0 round 8: the one refusal type
    """A field no bundled face can draw whole: it is not drawn (never a dropped letter); `reason` says why."""

    def __init__(self, text: str, face: str, missing: str):
        self.text, self.face, self.missing, self.code = text, face, missing, "no_glyph"
        self.scripts = scripts_of(missing)
        self.reason = (f"no bundled face draws {' '.join(missing)} ({', '.join(self.scripts)}), so {text!r} "
                       f"is not drawn (face {face})")
        super().__init__(self.reason)


def _instance(path: str, size: float, values: dict) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
    axes = inspect_font(path).axes
    if axes:
        font.set_variation_by_axes([values.get(tag, default) for tag, _lo, default, _hi in axes])
    return font


def _profile(font) -> tuple[float, float, float]:
    """(cap height px, REFERENCE's advance in cap heights, its ink density): a face's size, width and weight."""
    cap = -font.getbbox("H", anchor="ls")[1]
    advance = font.getlength(REFERENCE)
    im = Image.new("L", (math.ceil(advance) + 40, math.ceil(cap * 2) + 40), 0)
    ImageDraw.Draw(im).text((20, round(cap * 1.4) + 20), REFERENCE, font=font, fill=255, anchor="ls")
    ink = float(np.asarray(im, dtype=np.float64).sum()) / 255.0
    return float(cap), advance / cap, ink / (advance * cap)


def _solve(measure, lo: float, hi: float, target: float, steps: int = 14) -> float:
    """The axis value in [lo, hi] at which the increasing `measure` reaches `target` (a bound when it cannot)."""
    for _ in range(steps):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if measure(mid) < target else (lo, mid)
    return round((lo + hi) / 2, 1)


@lru_cache(maxsize=64)
def fallback_match(brand_path: str, brand_variations: tuple, fallback_path: str) -> tuple[tuple, float]:
    """The fallback face's axis values and size factor that match the brand face's instance: its width (REFERENCE's
    advance per cap height, on `wdth`), its colour (ink density, on `wght`) and its cap height (the factor).
    Measured on the faces themselves, so it holds for any brand face."""
    target = _profile(_instance(brand_path, _PROBE_PX, dict(brand_variations)))
    bounds = {tag: (lo, hi) for tag, lo, _default, hi in inspect_font(fallback_path).axes}
    values = {tag: default for tag, _lo, default, _hi in inspect_font(fallback_path).axes}

    def measured(tag, index):
        return lambda v: _profile(_instance(fallback_path, _PROBE_PX, {**values, tag: v}))[index]
    for _ in range(2):           # width moves colour a little and colour moves width: settle both
        for tag, index in (("wdth", 1), ("wght", 2)):
            if tag in bounds:
                values[tag] = _solve(measured(tag, index), *bounds[tag], target[index])
    factor = target[0] / _profile(_instance(fallback_path, _PROBE_PX, values))[0]
    return tuple(values.items()), round(factor, 4)


@lru_cache(maxsize=256)
def _fallback_font(fallback_path: str, brand_path: str, brand_variations: tuple, size: float):
    values, factor = fallback_match(brand_path, brand_variations, fallback_path)
    px = max(1, round(size * factor))
    font = FeaturedFont(fallback_path, px)
    # `.size` is the size the field was asked for (the brand face's), so a renderer that rebuilds a family's font
    # from a fitted font's size, or spaces lines by it, gets the design size; the face is rasterised at `_rr_px`,
    # its cap height matched to the brand face's (QF-94 review 1).
    font.size, font._rr_px = size, px
    axes = inspect_font(fallback_path).axes
    if axes:
        chosen = dict(values)
        font.set_variation_by_axes([chosen.get(tag, default) for tag, _lo, default, _hi in axes])
        font._rr_variations = tuple((tag, chosen.get(tag, default)) for tag, _lo, default, _hi in axes)
    font._rr_fallback_for = Path(brand_path).name
    return font


def raster_px(font) -> float:
    """The size `font` is rasterised at: its own size, or a fallback face's matched size (_fallback_font)."""
    return float(getattr(font, "_rr_px", font.size))


def choose_face(text, font):
    """The face `text` would be drawn in (as field_face), or None when no bundled face maps it; records nothing."""
    if not isinstance(text, str) or not text or getattr(font, "path", None) is None:
        return font
    path = str(font.path)
    if not _missing(path, text):
        return font
    for fallback in getattr(font, "_rr_fallbacks", ()):
        if not _missing(fallback, text):
            face = _fallback_font(fallback, path, getattr(font, "_rr_variations", ()),
                                  raster_px(font) if hasattr(font, "_rr_px") else font.size)
            face._rr_family = getattr(font, "_rr_family", None)
            face._rr_brand_font = font
            return face
    return None


@lru_cache(maxsize=16)
def _plain_face(path: str, size: float, variations: tuple) -> ImageFont.FreeTypeFont:
    font = ImageFont.FreeTypeFont(path, size)
    if variations:
        font.set_variation_by_axes([value for _tag, value in variations])
    return font


def plain_face(font) -> ImageFont.FreeTypeFont:
    """`font` itself, without the field-face lookup (a plain FreeTypeFont of its file, size and instance): it
    measures and masks missing glyphs as the face's .notdef and never refuses. Only for text another renderer
    draws (libass's captions, which take a system face for what the bundled faces lack) and for an operator-only
    sheet that is not art (the photo contact sheet's archive titles), never for art."""
    return _plain_face(str(font.path), raster_px(font), tuple(getattr(font, "_rr_variations", ())))


def field_face(text, font):
    """The face `text` is drawn in: `font` when it maps every character, else the first of its bundled fallback
    faces (font._rr_fallbacks, in order) that maps them all, matched to it (fallback_match): the whole field in
    one face. GlyphRefused when none does. Each fallback and refusal is recorded (record_glyph_event)."""
    face = choose_face(text, font)
    if face is font:
        return font
    path = str(font.path)
    missing = _missing(path, text)
    if face is not None:
        record_glyph_event("fallback", text, Path(path).name, missing, Path(str(face.path)).name)
        return face
    record_glyph_event("refused", text, Path(path).name, missing)
    raise GlyphRefused(text, Path(path).name, missing)


def brand_font(font):
    """The face a field was asked for (the brand face a fallback stands in for), to refit it at another size."""
    return getattr(font, "_rr_brand_font", None) or font


# The run's glyph ledger: ops.RunLog points it at output/<run>/glyph_faces.jsonl for the run's length; each event
# is written there once (and logged once), and the review card lists them (telegram_bot.glyph_notes).
LEDGER_NAME = "glyph_faces.jsonl"
_LEDGER: dict = {"path": None, "seen": set()}
_LEDGER_LOCK = threading.Lock()
_FIELD = threading.local()        # the field this thread is fitting and drawing (typography.drawable sets it)
_THREAD_LEDGER = threading.local()   # a ledger for this thread only (glyph_ledger_for_thread)


def begin_field(text: str) -> None:
    """`text` is the whole field this thread fits and draws next: its lines, words and fitting trials are parts of
    it, recorded as parts of it (part_of)."""
    _FIELD.text = text


@contextmanager
def surface(where: str):
    """What this thread is drawing ("Story frame 2", "cover", "end card", "graphic map", "design card chapter",
    "carousel slide 3", "captions"): every glyph event inside is labelled with it, for the review card."""
    before = (getattr(_FIELD, "where", None), getattr(_FIELD, "text", None))
    _FIELD.where, _FIELD.text = where, None
    try:
        yield
    finally:
        _FIELD.where, _FIELD.text = before



def on_surface(where: str, fn, *args, **kwargs):
    """fn(*args, **kwargs) drawn on the surface `where` (surface): for a stage submitted to a worker thread."""
    with surface(where):
        return fn(*args, **kwargs)


def set_glyph_ledger(path) -> None:
    with _LEDGER_LOCK:
        _LEDGER["path"], _LEDGER["seen"] = (Path(path) if path else None), set()


@contextmanager
def glyph_ledger_for_thread(path):
    """Glyph events this thread records go to `path` (a run's LEDGER_NAME) while inside, whatever the process-wide
    ledger is: a carousel drawn at its slot, days after its run, writes to that run's ledger (QF-81) without
    touching the ledger of a run being made meanwhile in another thread."""
    before = getattr(_THREAD_LEDGER, "state", None)
    _THREAD_LEDGER.state = {"path": Path(path), "seen": set()}
    try:
        yield
    finally:
        _THREAD_LEDGER.state = before


def record_glyph_event(kind: str, text: str, face: str, chars: str, fallback: str | None = None) -> None:
    """One string set in a fallback face ("fallback"), refused ("refused"), with emoji removed by the art gate
    ("emoji_removed"), or a caption whose characters no bundled face draws ("caption_system_face"): logged, and
    written to the run's glyph ledger once per surface. Every distinct string is written: one that is a part (a
    line, a word, a fitting trial) of the field this thread is drawing (begin_field) carries `part_of`, so the
    review card lists the field once. Never raises."""
    where = getattr(_FIELD, "where", None)
    key = (kind, text, face, fallback, where)
    field = getattr(_FIELD, "text", None)
    part_of = field if field and text != field and text.rstrip("…") in field else None
    ledger = getattr(_THREAD_LEDGER, "state", None) or _LEDGER
    with _LEDGER_LOCK:
        if key in ledger["seen"]:
            return
        ledger["seen"].add(key)
        path = ledger["path"]
    event = {"at": datetime.now(UTC).isoformat(), "kind": kind, "where": where, "text": text, "face": face,
             "fallback": fallback, "chars": chars, "scripts": scripts_of(chars)}
    if part_of:
        event["part_of"] = part_of
    if part_of:
        log.debug("Glyphs: %s part %.80r of %.80r (%s)", kind, text, part_of, where)
    elif kind == "refused":
        log.warning("No bundled face draws %s (%s): %.80r is refused (face %s, %s)", " ".join(chars),
                    ", ".join(event["scripts"]), text, face, where or "no surface named")
    else:
        log.info("Glyphs: %s %.80r in %s for %s (face %s)", kind, text, fallback or face, " ".join(chars), face)
    if path is None:
        return
    try:
        with _LEDGER_LOCK, path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as e:
        log.debug("Glyph event not recorded: %s", e)


@dataclass(frozen=True)
class Glyph:
    index: int        # glyph id in the face
    cluster: int      # the run's character index this glyph belongs to
    x: float          # pen position (px) of the glyph origin, offsets and tracking included
    y: float


@dataclass(frozen=True)
class GlyphRun:
    glyphs: tuple[Glyph, ...]
    advance: float    # the run's width (px): advances, kerning and the tracking between clusters


@lru_cache(maxsize=32)
def _face(path: str) -> hb.Face:
    return hb.Face(Path(path).read_bytes())


def _feature_values(features: tuple[str, ...], tracking: float) -> dict[str, bool]:
    # Tracking switches the optional ligatures off (a ligature would close the space tracking opens; libass does
    # the same); required shaping and mark attachment stay on. "-tag" switches a feature off.
    values = {"liga": not tracking, "clig": not tracking}
    values.update({feature.lstrip("-"): not feature.startswith("-") for feature in features})
    return values


# A range's en dash (brand_system SPEC figure.dash_gap_em; freeze SYS batch 1): at least that much ink gap each side
# of an en dash between two figures ("137–138"). Anton draws U+2013 as its hyphen (0.25 em) and sets it 0.04-0.06 em
# from the figures; a second brand's faces touch it (Montserrat, Cinzel: 0 em at "4–4"). Every run the repo shapes
# opens a span dash by the least spacing that brings the face's tightest digit pair to the token, the same on both
# sides, measured once per face on the glyphs shaping chooses (the `case` form included); a face that already holds
# the token is unchanged, and text without a figure span is never touched.
SPAN_DASH = "–"


def span_dashes(text: str) -> tuple[int, ...]:
    """The character indices of every en dash between two figures in `text` ("94–104": the dash)."""
    return tuple(i for i in range(1, len(text) - 1)
                 if text[i] == SPAN_DASH and text[i - 1].isdigit() and text[i + 1].isdigit())


def dash_gap_em() -> float:
    """The active brand's span-dash gap token (em), read now."""
    from .brand_system import tok
    return float(tok("figure.dash_gap_em"))


_GAP_PX = 200.0   # the size a face's span gap is measured at


def span_gap_band(path: str, size: float, variations: tuple[tuple[str, float], ...], text: str,
                  features: tuple[str, ...], gap: float = 0.0) -> tuple[float, float]:
    """(left, right) ink gap in px between a three-glyph span "a–b" and its dash, read in the dash's own rows (the
    nearest ink of each figure level with the dash), as the run is shaped with the span spacing for token `gap` (0:
    the face's own setting)."""
    run = _shape(path, size, variations, text, 0.0, features, gap)
    font = _glyph_font(path, size, variations)
    raster = ["-" + tag for tag in sorted(inspect_font(path).features)]
    pad = int(size * 2)
    canvas = np.zeros((pad * 2, int(run.advance) + pad * 2), dtype=bool)
    boxes = []
    for glyph in run.glyphs:
        mask, (ox, oy) = font.getmask2(chr(_GLYPH_CODEPOINT + glyph.index), anchor="ls", features=raster)
        arr = np.asarray(mask, dtype=np.uint8).reshape(mask.size[1], mask.size[0]) >= 128
        x0, y0 = round(pad // 2 + glyph.x + ox), round(pad + oy - glyph.y)
        layer = np.zeros_like(canvas)
        layer[y0:y0 + arr.shape[0], x0:x0 + arr.shape[1]] = arr
        boxes.append(layer)
    if len(boxes) != 3 or not boxes[1].any():
        return (math.inf, math.inf)
    rows = np.where(boxes[1].any(1))[0]
    cols = np.where(boxes[1].any(0))[0]
    band = slice(rows.min(), rows.max() + 1)
    left = np.where(boxes[0][band].any(0))[0]
    right = np.where(boxes[2][band].any(0))[0]
    gl = (cols.min() - 1 - left.max()) if left.size else math.inf
    gr = (right.min() - cols.max() - 1) if right.size else math.inf
    return (float(gl), float(gr))


@lru_cache(maxsize=64)
def _tightest_span_em(path: str, variations: tuple[tuple[str, float], ...], features: tuple[str, ...]) -> float:
    """The face's own tightest span-dash ink gap over every digit pair (em), less one px of the measure's rounding."""
    worst = math.inf
    for a in "0123456789":
        for b in "0123456789":
            worst = min(worst, *span_gap_band(path, _GAP_PX, variations, a + SPAN_DASH + b, features))
    return (worst - 1.0) / _GAP_PX if math.isfinite(worst) else math.inf


def _span_extra_em(path: str, variations: tuple[tuple[str, float], ...], features: tuple[str, ...],
                   gap: float) -> float:
    """The spacing (em, each side) a span dash takes in this face: the token less the face's tightest digit pair."""
    return max(0.0, gap - _tightest_span_em(path, variations, features)) if gap else 0.0


def span_extra_px(font, text, features=None) -> float:
    """The spacing (px, each side of each span dash) `font` sets `text`'s span dashes with (0 for none)."""
    if not span_dashes(text):
        return 0.0
    return _span_extra_em(str(font.path), getattr(font, "_rr_variations", ()), resolve_features(text, features),
                          dash_gap_em()) * raster_px(font)


@lru_cache(maxsize=16384)
def _shape(path: str, size: float, variations: tuple[tuple[str, float], ...], text: str,
           tracking: float, features: tuple[str, ...], gap: float = 0.0, unit_gap: float = 0.0) -> GlyphRun:
    """The shaped run; `gap`: the span-dash token (em) its figure spans are opened to (0: as the face sets them);
    `unit_gap` (freeze cycle 8): the data.unit_gap token (em) each unit space is closed to (0: the face's own space)."""
    run = _shape_spans(path, size, variations, text, tracking, features, gap)
    spaces = unit_spaces(text) if unit_gap else ()
    if not spaces or not run.glyphs:
        return run
    # each unit space (a figure, one space, its unit: "100 KM") closed so the ink gap from the figure's last glyph to
    # the unit's first is unit_gap em; never opened (a face whose space is already that tight keeps it)
    glyphs = list(run.glyphs)
    shift_total = 0.0
    for at in spaces:
        before = [k for k, g in enumerate(glyphs) if g.cluster < at]
        after = [k for k, g in enumerate(glyphs) if g.cluster > at]
        if not before or not after:
            continue
        left, right = glyphs[before[-1]], glyphs[after[0]]
        ink_l = _glyph_ink(path, size, variations, left.index)
        ink_r = _glyph_ink(path, size, variations, right.index)
        if ink_l is None or ink_r is None:
            continue
        now = (right.x + ink_r[0]) - (left.x + ink_l[2])
        delta = min(0.0, unit_gap * size - now)
        if delta:
            for k in after:
                g = glyphs[k]
                glyphs[k] = Glyph(g.index, g.cluster, g.x + delta, g.y)
            shift_total += delta
    return GlyphRun(tuple(glyphs), run.advance + shift_total)


# Freeze cycle 8 (captype, TY-A1 / TY-R10-MONO / TY-R1-DATA): the data.unit_gap token drawn by construction. A data
# label set in the data face as one string ("100 KM", "0 M", "40 MI": scale bars, specimen lines, any drawing's own
# figure with its unit) took the fixed-pitch face's whole word space between figure and unit, 1.0-1.05 cap, where the
# rulers (ruler_label, two runs) join them at data.unit_gap (0.25 em, about 0.36 cap). Every draw, measure and mask of
# the data face now closes such a space to the token, so no surface can set the whole word space there.
def unit_spaces(text: str) -> tuple[int, ...]:
    """The character indices of every space between a figure and its unit in `text` (typography's one figure reader:
    "100 KM", "0 M", "1,073 FT"; never a space before a word that is not a unit, "2019 CC")."""
    if not isinstance(text, str) or " " not in text or not any(c.isdigit() for c in text):
        return ()
    from .typography import _FIGURE, _figure_ok
    return tuple(m.start("sep") for m in _FIGURE.finditer(text) if m.group("sep") == " " and _figure_ok(m))


def unit_gap_em() -> float:
    """The active brand's data.unit_gap token (em), read now."""
    from .brand_system import tok
    return float(tok("data.unit_gap"))


def data_face(font) -> bool:
    """Whether `font` is the active brand's data face (the data_label, credit and badge roles' family)."""
    try:
        from . import brand
        return str(getattr(font, "_rr_family", "") or "") == str(brand.active().font("data"))
    except Exception:  # noqa: BLE001  no brand configured: no data face
        return False


def unit_narrow_px(font, text, features=None) -> float:
    """The px `font` closes `text`'s unit spaces by (0 unless `font` is the data face and the text has one)."""
    if not isinstance(text, str) or not data_face(font) or not unit_spaces(text):
        return 0.0
    plain = _shape_spans(str(font.path), raster_px(font), getattr(font, "_rr_variations", ()), text, 0.0,
                         resolve_features(text, features), dash_gap_em() if span_dashes(text) else 0.0)
    closed = shape(text, font, 0, features)
    return max(0.0, plain.advance - closed.advance)


@lru_cache(maxsize=16384)
def _shape_spans(path: str, size: float, variations: tuple[tuple[str, float], ...], text: str,
                 tracking: float, features: tuple[str, ...], gap: float = 0.0) -> GlyphRun:
    if not text:
        return GlyphRun((), 0.0)
    dashes = span_dashes(text) if gap else ()
    extra = _span_extra_em(path, variations, features, gap) * size if dashes else 0.0
    font = hb.Font(_face(path))
    scale = round(size * 64)
    font.scale = (scale, scale)
    font.ppem = (round(size), round(size))
    if variations:
        font.set_variations(dict(variations))
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(font, buffer, _feature_values(features, tracking))
    infos, positions = buffer.glyph_infos, buffer.glyph_positions
    glyphs = []
    x = y = 0.0
    for index, (info, pos) in enumerate(zip(infos, positions)):
        opens = extra and info.cluster in dashes and (index == 0 or infos[index - 1].cluster != info.cluster)
        x += extra if opens else 0.0
        glyphs.append(Glyph(info.codepoint, info.cluster, x + pos.x_offset / 64, y + pos.y_offset / 64))
        x += pos.x_advance / 64
        y += pos.y_advance / 64
        if extra and info.cluster in dashes and (index + 1 == len(infos) or infos[index + 1].cluster != info.cluster):
            x += extra
        if index + 1 < len(infos) and infos[index + 1].cluster != info.cluster:
            x += tracking          # between clusters only: a base letter keeps its combining marks
    return GlyphRun(tuple(glyphs), x)


def shape_in_face(text: str, font, tracking: float = 0, features=None) -> GlyphRun:
    """`text` shaped in `font` itself, missing glyphs and all (their .notdef advance): for a measure of text that
    another renderer draws (libass's captions, which take a system face for what the bundled ones lack)."""
    return _shape(str(font.path), raster_px(font), getattr(font, "_rr_variations", ()),
                  text, float(tracking), resolve_features(text, features))   # libass sets no span spacing


def shape(text: str, font, tracking: float = 0, features=None) -> GlyphRun:
    """`text` shaped in `font` (its size and variation instance) with `features` (None: default_features) and
    `tracking` px between clusters. A field `font` cannot map whole is shaped in its field_face (QF-94)."""
    font = field_face(text, font)
    return _shape(str(font.path), raster_px(font), getattr(font, "_rr_variations", ()),
                  text, float(tracking), resolve_features(text, features),
                  dash_gap_em() if span_dashes(text) else 0.0,
                  unit_gap_em() if data_face(font) and unit_spaces(text) else 0.0)


@lru_cache(maxsize=16)
def _encoded_glyphs(path: str) -> dict[int, str]:
    """Glyph id -> a character the source cmap maps to it (the lowest code point), for glyphs with Unicode access."""
    with TTFont(path, lazy=True) as font:
        result: dict[int, str] = {}
        for codepoint, name in sorted((font.getBestCmap() or {}).items()):
            result.setdefault(font.getGlyphID(name), chr(codepoint))
        return result


@lru_cache(maxsize=16)
def _glyph_font_data(path: str) -> bytes:
    """The face with a private glyph-id cmap added in memory (the bundled file is never changed).

    HarfBuzz has already chosen and placed the glyphs; this lets Pillow rasterise a chosen glyph that has no
    Unicode mapping of its own (a small capital, a case form, a ligature) without shaping it again. The source
    mappings stay in the table: FreeType's auto-hinter classifies outlines through the Unicode cmap.
    """
    with TTFont(path, recalcTimestamp=False) as font:
        order = font.getGlyphOrder()
        if len(order) > 65534:
            raise ValueError("Font exceeds the reserved glyph-address range")
        cmap = CmapSubtable.newSubtable(12)
        cmap.platformID, cmap.platEncID, cmap.language = 3, 10, 0
        cmap.cmap = dict(font.getBestCmap() or {})
        cmap.cmap.update({_GLYPH_CODEPOINT + index: name for index, name in enumerate(order)})
        font["cmap"].tables = [cmap]
        out = io.BytesIO()
        font.save(out)
        return out.getvalue()


@lru_cache(maxsize=128)
def _glyph_font(path: str, size: float, variations: tuple[tuple[str, float], ...]):
    font = ImageFont.truetype(io.BytesIO(_glyph_font_data(path)), size, layout_engine=ImageFont.Layout.RAQM)
    axes = inspect_font(path).axes
    if axes:
        chosen = dict(variations)
        font.set_variation_by_axes([chosen.get(tag, default) for tag, _lo, default, _hi in axes])
    return font


@lru_cache(maxsize=2048)
def _glyph_ink(path: str, size: float, variations: tuple[tuple[str, float], ...], index: int):
    """The rasterised ink box of glyph `index` (shaping has already chosen it), relative to its origin on the
    baseline; None for a glyph with no ink (a space)."""
    font = _glyph_font(path, size, variations)
    features = ["-" + tag for tag in sorted(inspect_font(path).features)]
    mask, offset = font.getmask2(chr(_GLYPH_CODEPOINT + index), anchor="ls", features=features)
    box = mask.getbbox()
    return None if box is None else (offset[0] + box[0], offset[1] + box[1],
                                     offset[0] + box[2], offset[1] + box[3])


def run_ink_bounds(run: GlyphRun, font):
    """The ink box of a shaped run in `font` (left, top, right, bottom; baseline at y 0), from each chosen glyph's
    own raster at its shaped position, so a long line is measured without rasterising it whole; None when the run
    has no ink."""
    boxes = []
    for glyph in run.glyphs:
        box = _glyph_ink(str(font.path), raster_px(font), getattr(font, "_rr_variations", ()), glyph.index)
        if box is not None:
            boxes.append((box[0] + glyph.x, box[1] - glyph.y, box[2] + glyph.x, box[3] - glyph.y))
    if not boxes:
        return None
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def _raster_char(glyph_index: int, encoded: dict[int, str]) -> str | None:
    """The character a chosen glyph is rasterised through: its own Unicode character, unless it has none or it is a
    mark (Mn/Mc/Me), which Pillow's raqm would shape again on its own (a lone combining mark is set on a dotted
    circle, drawn 30 px past the run's measured ink: measure sweep r7 #19); None: the private glyph-id code point."""
    char = encoded.get(glyph_index)
    if char is None or unicodedata.category(char) in ("Mn", "Mc", "Me"):
        return None
    return char


def _placed_glyphs(run: GlyphRun, xy, text: str, font, anchor: str, features, whole: bool = False):
    """([(position, char, raster font)], raster features): every glyph of `run` where it is drawn for `xy` and the
    Pillow `anchor`. `whole`: the run is drawn whole by Pillow (draw_run untracked), so its left origin is the one
    Pillow's own anchor gives (the measure sweep r7 #14: half the unhinted HarfBuzz advance put a centred or
    right-anchored glyph mask up to a pixel off the drawn glyph)."""
    if len(anchor) != 2 or anchor[0] not in "lmr" or anchor[1] not in "atmsbd":
        raise ValueError(f"Unsupported text anchor: {anchor}")
    feats = list(features)
    if whole and anchor[0] != "l":
        x = xy[0] + font.getbbox(text, anchor=anchor, features=feats)[0] - font.getbbox(
            text, anchor="l" + anchor[1], features=feats)[0]
    else:
        x = xy[0] - (run.advance / 2 if anchor[0] == "m" else run.advance if anchor[0] == "r" else 0)
    # the vertical anchor from the same run, set with the same features
    a = font.getbbox(text, anchor="l" + anchor[1], features=feats)
    baseline = font.getbbox(text, anchor="ls", features=feats)
    y = xy[1] + a[1] - baseline[1]
    path = str(font.path)
    encoded = _encoded_glyphs(path)
    raster_features = ["-" + tag for tag in sorted(inspect_font(path).features)]   # draw the chosen glyph as is
    variations = getattr(font, "_rr_variations", ())
    placed = []
    for glyph in run.glyphs:
        char = _raster_char(glyph.index, encoded)
        raster_font = font if char is not None else _glyph_font(path, raster_px(font), variations)
        if char is None:
            char = chr(_GLYPH_CODEPOINT + glyph.index)
        placed.append(((x + glyph.x, y - glyph.y), char, raster_font))
    return placed, raster_features


def check_colour(font, fill) -> None:
    """Round 3 (lander ruling F5): where a draw passes a colour, a role's font is checked in it too (brand_system
    check_type with the colour: one of the role's palette roles, ROLE_COLOURS), refused (TokenRefused) otherwise.
    An untagged font, or a draw with no colour, passes."""
    role = getattr(font, "_rr_role", None)
    if role is not None and isinstance(fill, (tuple, list)) and len(fill) >= 3:
        from .brand_system import check_type
        check_type(role[0], role[1], font.size, role[2], colour=tuple(fill[:3]), surface=role[4], declared=role[3])


def draw_run(draw, xy, text: str, font, fill, anchor="la", tracking=0, stroke=0, stroke_fill=None, features=None):
    """Draws `text` as shape() measures it at `xy` (a Pillow anchor) and returns the drawn box (stroke included).

    Untracked, Pillow's raqm draws the run whole with the same features. Tracked, each glyph HarfBuzz chose is
    drawn at its shaped position, the strokes of the whole run first and the fills over them (as Pillow draws a
    stroked run), so a kerned neighbour's stroke never cuts into a letter. A field `font` cannot map whole is drawn
    in its field_face (QF-94)."""
    check_colour(font, fill)
    font = field_face(text, font)
    features = resolve_features(text, features)
    if not tracking and not span_extra_px(font, text, features) and not unit_narrow_px(font, text, features):
        draw.text(xy, text, font=font, fill=fill, anchor=anchor, features=list(features),
                  stroke_width=stroke, stroke_fill=stroke_fill)
        return tuple(round(value) for value in draw.textbbox(
            xy, text, font=font, anchor=anchor, features=list(features), stroke_width=stroke))
    run = shape(text, font, tracking, features)
    if not run.glyphs:
        return (round(xy[0]), round(xy[1]), round(xy[0]), round(xy[1]))
    placed, raster_features = _placed_glyphs(run, xy, text, font, anchor, features)
    passes = ((stroke_fill if stroke_fill is not None else fill, stroke), (fill, 0)) if stroke else ((fill, 0),)
    for ink, width in passes:
        for position, char, raster_font in placed:
            draw.text(position, char, font=raster_font, fill=ink, anchor="ls", stroke_width=width,
                      features=raster_features)
    boxes = [draw.textbbox(position, char, font=raster_font, anchor="ls", stroke_width=stroke,
                           features=raster_features) for position, char, raster_font in placed]
    if getattr(_DRAWS, "on", False) and unit_spaces(text) and data_face(font):
        _record_run_label(text, font, placed, raster_features)
    return (math.floor(min(box[0] for box in boxes)), math.floor(min(box[1] for box in boxes)),
            math.ceil(max(box[2] for box in boxes)), math.ceil(max(box[3] for box in boxes)))


def glyph_masks(size, xy, text: str, font, anchor="la", tracking=0, features=None):
    """Every glyph of `text` as draw_run places it, each rasterised into ITS OWN mask: [(cluster, box, mask)], box the
    glyph's ink box on a canvas of `size` (left, top, right, bottom) and mask its "L" crop there. From the shaping
    itself (HarfBuzz's glyphs, positions and advances, tracking and kerning included), never from ink connectivity, so
    a glyph stays one glyph when tracking or kerning makes neighbours touch (design-freeze cycle 0 round 4)."""
    from PIL import Image as _Image
    from PIL import ImageDraw as _ImageDraw
    font = field_face(text, font)
    features = resolve_features(text, features)
    run = shape(text, font, tracking, features)
    if not run.glyphs:
        return []
    placed, raster_features = _placed_glyphs(run, xy, text, font, anchor, features,
                                             whole=not tracking and not span_extra_px(font, text, features)
                                             and not unit_narrow_px(font, text, features))
    out = []
    for (pos, char, raster_font), glyph in zip(placed, run.glyphs):
        box = _ImageDraw.Draw(_Image.new("L", (1, 1))).textbbox(pos, char, font=raster_font, anchor="ls",
                                                                 features=raster_features)
        x0, y0 = max(0, math.floor(box[0]) - 1), max(0, math.floor(box[1]) - 1)
        x1, y1 = min(size[0], math.ceil(box[2]) + 1), min(size[1], math.ceil(box[3]) + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        m = _Image.new("L", (x1 - x0, y1 - y0), 0)
        _ImageDraw.Draw(m).text((pos[0] - x0, pos[1] - y0), char, font=raster_font, fill=255, anchor="ls",
                                features=raster_features)
        if m.getbbox() is None:
            continue
        out.append((glyph.cluster, (x0, y0, x1, y1), m))
    return out
