"""
src/typography.py
=================
Shared font loading and text fitting for every still-image renderer.
Copy comes from an LLM, so its length is not fixed: text is shrunk, then wrapped,
to stay inside the safe width instead of running off the canvas.
"""

import re as _re_mod
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import FONTS_DIR
from .font_engine import (
    FeaturedFont,
    begin_field,
    brand_font,
    draw_run,
    field_face,
    inspect_font,
    record_glyph_event,
    resolve_features,
    shape,
)
from .refusal import LayoutError
from .unit_trace import in_brackets

if TYPE_CHECKING:
    from .moving_text import Move

FONT_FILES = {"Anton": "Anton-Regular.ttf", "Montserrat": "Montserrat-Variable.ttf", "Cinzel": "Cinzel-Variable.ttf",
              "IBM Plex Mono": "IBMPlexMono-SemiBold.ttf"}
VARIABLE_WEIGHTS = {"Montserrat": 600, "Cinzel": 700}  # SemiBold labels; Bold display serif for titles (art direction, 2026-10-24)
# Static families: one file per weight. IBM Plex Mono 2.5.0 (OFL 1.1, fonts/license_evidence.json) is the data font
# from 2026-10-29 (visual critic round 4): figures, units beside a figure, photo credits. Fixed-pitch,
# so a count-up's digits hold their place, with a plain zero (JetBrains Mono's dotted one reads as code).
STATIC_WEIGHTS = {"IBM Plex Mono": {500: "IBMPlexMono-Medium.ttf", 600: "IBMPlexMono-SemiBold.ttf"}}
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm")
# Fallback faces (QF-94; operator ruling 2026-11-10): Noto subsets for Greek, Cyrillic and extended Latin (SIL OFL
# 1.1, fonts/license_evidence.json, scripts/build_fallback_fonts.py). A field its family cannot draw whole is set
# in the first of these that can (the family's own style first), matched to the family's weight, width and cap
# height by measurement (font_engine.field_face); then the other brand faces; never a dropped letter.
# FALLBACK_STYLE names a family's style when it is not sans (a brand change, QF-87, edits these two tables only).
FALLBACK_FILES = {"sans": "NotoSans-LGC.ttf", "serif": "NotoSerif-LGC.ttf"}
FALLBACK_STYLE = {"Cinzel": "serif"}


def font_file(name: str, weight: Optional[int] = None) -> str:
    """The bundled file for a family (and, for a static family, the weight nearest `weight`)."""
    from .font_assets import DERIVED_FAMILIES, derived_font
    if name in DERIVED_FAMILIES:
        return str(derived_font(name))
    if name in STATIC_WEIGHTS and weight:
        files = STATIC_WEIGHTS[name]
        return files[min(files, key=lambda w: abs(w - weight))]
    return FONT_FILES[name]


def bundled_font_files() -> List[str]:
    """Every font file a renderer may load (for checkpoints and the release's font-rights check)."""
    files = list(FONT_FILES.values()) + [f for weights in STATIC_WEIGHTS.values() for f in weights.values()]
    return list(dict.fromkeys(files + list(FALLBACK_FILES.values())))


def fallback_files(name: str) -> list[str]:
    """The faces a family's field may be set in when the family cannot draw it, in the order they are tried: the
    Noto subset of its own style (FALLBACK_STYLE), the other Noto subset, then the other brand faces (the
    ruling refuses a field only when no bundled face has its glyphs: Cinzel has no arrow, Montserrat has)."""
    style = FALLBACK_STYLE.get(name, "sans")
    own = {FONT_FILES.get(name), *STATIC_WEIGHTS.get(name, {}).values()}
    noto = [FALLBACK_FILES[style]] + [f for k, f in FALLBACK_FILES.items() if k != style]
    others = [f for f in bundled_font_files() if f not in own and f not in noto]
    # a face with a weight axis first: its weight is matched to the family's (font_engine.fallback_match)
    return noto + sorted(others, key=lambda f: not any(a[0] == "wght" for a in inspect_font(str(FONTS_DIR / f)).axes))


@lru_cache(maxsize=96, typed=True)
def get_font(name: str, size: int, fonts_dir: Path = FONTS_DIR, weight: Optional[int] = None,
             role: Optional[str] = None) -> ImageFont.FreeTypeFont:
    """A bundled font at `size`; `weight` picks an instance of a variable font (the type hierarchy uses
    Montserrat 500/600/700 and Cinzel 700) or a static family's file (IBM Plex Mono 500/600), else the pinned
    default. `name` may be the display role's brand.DisplayFace (cycle 0 round 8, ruling 6): `size` is then in the
    system's reference units and the face is rasterised at size x its px_scale (font._rr_px), `.size` staying the
    size asked for, as a QF-94 fallback face does (the cache is typed: a DisplayFace never shares a plain family's
    entry)."""
    from .font_assets import DERIVED_FAMILIES, derived_font
    if isinstance(size, float) and size.is_integer():
        # round 7: a ladder size computed in float (150.0) is the integer size; a shared font cache would otherwise hand
        # an integer caller a font whose .size is a float (Image.new then refuses it)
        size = int(size)
    scale = getattr(name, "px_scale", None) if type(name) is not str else None
    family = str.__str__(name) if scale is not None else name
    path = derived_font(family, fonts_dir) if family in DERIVED_FAMILIES else fonts_dir / font_file(family, weight)
    if not path.exists():
        raise FileNotFoundError(f"Required font missing: {path}")
    raster = max(1, round(size * scale)) if scale is not None else size
    font = FeaturedFont(str(path), raster)   # default OpenType features on every measure and mask (font_engine)
    if scale is not None:
        font.size, font._rr_px = size, raster
    font._rr_family = name
    font._rr_fallbacks = tuple(str(fonts_dir / f) for f in fallback_files(family) if (fonts_dir / f).is_file())
    if family in VARIABLE_WEIGHTS:
        # Variable fonts default to their lightest instance; pin a legible weight.
        axes = inspect_font(str(path)).axes
        chosen = {"wght": weight or VARIABLE_WEIGHTS[family]}
        values = []
        for tag, minimum, default, maximum in axes:
            value = chosen.get(tag, default)
            if not minimum <= value <= maximum:
                raise ValueError(f"Font axis {tag} value {value} is outside {minimum}..{maximum}")
            values.append(value)
        font.set_variation_by_axes(values)
        font._rr_variations = tuple((axis[0], value) for axis, value in zip(axes, values))
    if role is not None:
        # freeze cycle 8 round 4 (lander ruling F5): a panel surface's font site names its type role (a TYPE role, or
        # a DECLARED_SIZES exception "role.rule"); the font is its own cache entry (role is in the key) and every draw
        # of it is recorded with that role (font_engine.draw_records), so off-token draws are counted per role. The
        # site's canvas is its caller's: refusal at the draw stays role_font's (a role, canvas and tier)
        font._rr_tag = str(role)
    return font


def role_font(name, role: str, canvas: str, tier: int = 0, width: float | None = None, weight: Optional[int] = None,
              px: float | None = None, surface: str = "", declared: str | None = None) -> ImageFont.FreeTypeFont:
    """Freeze cycle 8 (captype item 2): a font asked for by its type ROLE on its canvas class (brand_system.role_px:
    the role's `tier` of its token sizes, scaled to a frame `width` wide), or at an explicit `px` that must be one of
    them (or a DECLARED_SIZES exception named by `declared`). Off the table it is refused (brand_system.TokenRefused,
    a LayoutError), never made; the font it returns carries its role, and every draw of it is checked again
    (font_engine.FeaturedFont.getmask2). `name` is the role's family (a brand font role's face)."""
    from . import brand_system
    size = brand_system.role_px(role, canvas, tier, width) if px is None else float(px)
    brand_system.check_type(role, canvas, size, width, surface=surface, declared=declared)
    font = _role_font(name, size, weight, (role, canvas, width, declared, surface))
    return font


@lru_cache(maxsize=96)
def _role_font(name, size: float, weight: Optional[int], role: tuple) -> ImageFont.FreeTypeFont:
    """A font of its own for a role (never the shared get_font instance, which other callers draw untagged; a copy
    would reload the face without its variation instance), made as get_font makes it."""
    # the uncached maker (a size observer that replaced get_font with a plain function is called as it is)
    make = getattr(get_font, "__wrapped__", get_font)
    font = make(name, int(size) if float(size).is_integer() else size, weight=weight)
    try:
        font._rr_role = role
    except AttributeError:   # an observer's stand-in object that takes no attributes
        pass
    return font


def font_role(font) -> str | None:
    """The type role a font was made for (role_font), else None."""
    got = getattr(font, "_rr_role", None)
    return got[0] if got else None


def font_tag(font) -> str | None:
    """Round 7 (lander ruling F5): the type role a font carries, made by role_font or tagged at its get_font site
    (a fallback face: the font its field asked for), else None. A font refitted from another (another size of the
    same field) is tagged with this, so it keeps its caller's role."""
    for f in (font, getattr(font, "_rr_brand_font", None)):
        got = font_role(f) or getattr(f, "_rr_tag", None)
        if got:
            return got
    return None


# No emoji in rendered art (the binding gates): Montserrat has none for emoji or their variation selector, so a
# writer's emoji at the end of the carousel's closing line was drawn as two empty boxes, "□□" (production carousel,
# 2026-10-29). Pictographs, dingbats, flags, the joiner and the variation selectors are removed wherever art text is
# fitted or drawn (recorded). Every other character is kept (QF-94: removing the ones a face had no glyph for drew
# "ΑΓΙΑ ΣΟΦΙΑ" as "Σ" in Anton): a field the face cannot draw whole is set in a fallback face, or refused.
ART_EMOJI = _re_mod.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u200D\uFE0E\uFE0F\u20E3]")


def drawable(text: str, font) -> str:
    """`text` as the gates allow it on art: emoji removed and the spaces they leave tidied ("marvel 🌍." ->
    "marvel."), the removal recorded. Never a letter less (QF-94): the field is checked against `font` (a
    FreeTypeFont or a bundled family name) and its fallback faces here, so a field set in a fallback face is
    recorded whole before it is fitted, and one no bundled face can draw raises GlyphRefused (the card that
    asked for it is refused with that reason). Plain ASCII is returned as it is."""
    if not text or text.isascii():
        return text or ""
    if isinstance(font, str):
        font = get_font(font, 40)
    out = ART_EMOJI.sub("", text)
    if out != text:
        out = _re_mod.sub(r"[^\S\n]{2,}", " ", out)
        out = _re_mod.sub(r"[^\S\n]+([.,!?;:…])", r"\1", out).strip()
        face = Path(str(getattr(font, "path", "") or "")).name
        record_glyph_event("emoji_removed", text, face, "".join(dict.fromkeys(ART_EMOJI.findall(text))))
    begin_field(out)      # what is fitted and drawn next are this field's parts: recorded with it, once
    field_face(out, font)
    return out


def field_font(text: str, font):
    """The face a whole field is drawn in (font_engine.field_face): `font`, or its matched fallback face when
    `font` cannot draw every character of `text`. For a renderer that draws a field's lines or words one at a
    time, so they all take the field's face. GlyphRefused when no bundled face can draw it."""
    if isinstance(font, str):
        font = get_font(font, 40)
    return field_face(drawable(text, font), font)


def text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> Tuple[int, int]:
    bb = draw.textbbox((0, 0), text, font=font, anchor="lt")
    return bb[2] - bb[0], bb[3] - bb[1]


def fit_font(draw: ImageDraw.ImageDraw, text: str, name: str, size: int, max_width: int, min_size: int,
             role: Optional[str] = None) -> ImageFont.FreeTypeFont:
    """Largest font <= size (down to min_size, the floor itself always tried) at which `text`'s DRAWN ink fits
    `max_width` on one line; TextFitError when not even the floor does (measure sweep r7 #8: the floor font came
    back regardless, and a live label drew 896 px of ink in a 546 px room, outside the Reel safe zone). A fit never
    hands back a font that overflows its room: the caller's surface is refused (LayoutError) instead."""
    font = None
    for s in list(range(size, min_size - 1, -2)) + ([min_size] if (size - min_size) % 2 else []) or [min_size]:
        font = get_font(name, s, role=role)
        if text_size(draw, text, font)[0] <= max_width:
            return font
    raise TextFitError(text, [text], font, max_width, 1)


NBSP = " "


def _words(text: str) -> List[str]:
    """Words split at ordinary white space only: a no-break space (glue) holds a figure to its unit."""
    return [w for w in _re_mod.split(r"[^\S ]+", text or "") if w]


def _plain(text: str) -> str:
    return (text or "").replace(NBSP, " ")


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    """Greedy word wrap. A figure glued to its unit (glue) moves to the next line with it; the lines come back
    with ordinary spaces (they are drawn and compared as the writer wrote them)."""
    lines: List[str] = []
    current = ""
    for word in _words(glue(text)):
        candidate = f"{current} {word}".strip()
        if current and text_size(draw, _plain(candidate), font)[0] > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return [_plain(ln) for ln in lines]


def balanced_wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int,
                  stroke: int = 0, max_lines: Optional[int] = None) -> List[str]:
    """`text` on as many lines as the greedy wrap needs at `max_width`, broken so the widest line is as narrow as
    it can be (visual overhaul, 2026-10-29: the greedy wrap left one-word last lines, "rings." alone under two
    full ones). The narrowest width that still wraps into the same number of lines is found by bisection; the
    lines are the greedy wrap at that width, so a figure still never breaks from its unit."""
    lines = wrap_text(draw, text, font, max_width - 2 * stroke)
    if len(lines) < 2:
        return lines
    words = _words(glue(text))
    lo = max(line_width(draw, _plain(w), font, stroke) for w in words)
    hi = max_width
    best = lines
    while lo < hi:
        mid = (lo + hi) // 2
        trial = wrap_text(draw, text, font, mid - 2 * stroke)
        if len(trial) <= len(lines) and all(line_width(draw, ln, font, stroke) <= mid for ln in trial):
            best, hi = trial, mid
        else:
            lo = mid + 1
    return policy_lines(draw, text, font, max_width, ruled_lines(draw, text, font, max_width, best, stroke), stroke,
                        max_lines)


def policy_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int,
                 lines: List[str], stroke: int = 0, max_lines: Optional[int] = None) -> List[str]:
    """Freeze cycle 5 (TEXT stream): `lines` (a wrap of `text`) under the ONE breaking policy (src/line_policy.py).
    Lines with no violation are returned as they are (no pixel moves where the policy already held). Otherwise the
    text is re-broken by line_policy.wrap at the same size: on the same number of lines, or one more where the box
    allows it (`max_lines`) and that removes a violation (reflow at the same size comes before any smaller size). A
    violation no break removes stays (traced: line_policy.note; the RECORD is the renderer's own, of the lines it
    draws: line_policy.drawn_record); a word is never dropped."""
    from . import line_policy
    if len(lines) < 2 or not line_policy.violations(lines):
        return lines
    record: dict = {}
    got = line_policy.wrap(glue(text), lambda t: line_width(draw, _plain(t), font, stroke), max_width,
                           max_lines=max(len(lines), max_lines or 0) if max_lines else len(lines),
                           min_lines=len(lines), record=record)
    out = [_plain(ln) for ln in got] if got else lines
    if " ".join(out).split() != " ".join(lines).split():
        out = lines                      # never another text than the caller's
    left = line_policy.violations(out)
    if len(left) > len(line_policy.violations(lines)):
        out, left = lines, line_policy.violations(lines)
    if left:
        line_policy.note(out, left, width=max_width, size=getattr(font, "size", None))
    return out


def ruled_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int,
                lines: List[str], stroke: int = 0) -> List[str]:
    """`lines` (a wrap of `text`), unless a line other than the last ends where the heading engine never ends a line
    (heading.break_points: brand_system.LINE_END_NEVER, a quantity never cut; the last-resort words allowed): then the
    break into the same number of lines whose every cut is a break point, its widest line the narrowest, where one
    holds within `max_width`; else `lines` as they were (freeze cycle 3, SYS-A-5 / SYS-S2-1: "AMBER IN / COMPLETED
    ROOM" on a number card's label; one never-end list for every wrapper, the heading engine's)."""
    if len(lines) < 2:
        return lines
    from .heading import break_points
    words = [_plain(t) for t in glue(text).split(" ") if t]
    cuts, i = [], 0
    for ln in lines[:-1]:
        acc: List[str] = []
        while i < len(words) and " ".join(acc) != " ".join(ln.split(" ")):
            acc.append(words[i])
            i += 1
        if " ".join(acc) != " ".join(ln.split(" ")):
            return lines              # the lines are not this text's words (a caller's own split): leave them
        cuts.append(i)
    allowed = set(break_points(words, last_resort=True))
    if all(c in allowed for c in cuts):
        return lines
    n, rows = len(words), len(lines)
    width: dict = {}

    def w(a: int, b: int) -> float:
        if (a, b) not in width:
            width[(a, b)] = line_width(draw, " ".join(words[a:b]), font, stroke)
        return width[(a, b)]
    starts = [0] + sorted(allowed)
    # best[(j, r)]: (widest line, previous cut) for words[:j] on r lines, every cut allowed
    best: dict = {(0, 0): (0.0, None)}
    for r in range(1, rows + 1):
        ends = range(n, n + 1) if r == rows else sorted(allowed)
        for j in ends:
            for a in starts:
                if a >= j or (a, r - 1) not in best:
                    continue
                wide = w(a, j)
                if wide > max_width:
                    continue
                cand = max(best[(a, r - 1)][0], wide)
                if (j, r) not in best or cand < best[(j, r)][0]:
                    best[(j, r)] = (cand, a)
    if (n, rows) not in best:
        return lines
    out, j = [], n
    for r in range(rows, 0, -1):
        a = best[(j, r)][1]
        out.append(" ".join(words[a:j]))
        j = a
    return out[::-1]


import logging as _logging

_log = _logging.getLogger(__name__)
FIT_MIN_RATIO = 0.75   # a text block may shrink to three quarters of its design size before anything else


def _font_name(font: ImageFont.FreeTypeFont) -> Optional[str]:
    if getattr(font, "_rr_family", None):
        return font._rr_family
    base = Path(getattr(font, "path", "") or "").name
    return next((n for n, f in FONT_FILES.items() if f == base), None) or next(
        (n for n, files in STATIC_WEIGHTS.items() if base in files.values()), None)


def fit_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int,
              max_lines: int, min_ratio: Optional[float] = None) -> Tuple[List[str], ImageFont.FreeTypeFont]:
    """The lines to draw and the font to draw them with: the whole text, shrunk (down to FIT_MIN_RATIO of its size)
    until it fits `max_lines` of `max_width`, else TextFitError (QF-23). It kept whole sentences while they fitted
    (operator, 2026-10-25: never a cut sentence), but a later sentence can qualify an earlier one ("Its maker
    remains unknown."), so none is dropped; nor does a text run past its block any more."""
    font = brand_font(font)     # a field already set in a fallback face is refitted from its own face's sizes
    text = drawable(" ".join((text or "").split()), font)
    if not text:
        return [], font
    name = _font_name(font)
    ratio = FIT_MIN_RATIO if min_ratio is None else min_ratio  # 1.0: never smaller (Story body, 2026-10-25)
    sizes = [font.size] + ([s for s in range(font.size - 2, int(font.size * ratio) - 1, -2)] if name else [])
    for size in sizes:
        f = field_face(text, font if size == font.size else get_font(name, size, role=font_tag(font)))   # one face
        lines = wrap_text(draw, text, f, max_width)
        if len(lines) <= max_lines and all(line_width(draw, line, f) <= max_width for line in lines):
            if size != font.size:
                _log.info("Text set at %dpx instead of %dpx to fit %d lines: %.60s", size, font.size, max_lines, text)
            return (balanced_wrap(draw, text, f, max_width) if len(lines) > 1 else lines), f
    f = field_face(text, font if len(sizes) == 1 else get_font(name, sizes[-1], role=font_tag(font)))
    raise TextFitError(text, wrap_text(draw, text, f, max_width), f, max_width, max_lines)


# LayoutError: the one refusal type (src/refusal.py, cycle 0 round 8), imported here where every renderer reads it


class TextFitError(LayoutError):
    """Checked copy that fits no permitted size and line count whole (QF-23: nothing is dropped, cut or ended with
    an ellipsis). `lines` is the whole copy wrapped at the last size tried, so a trial (probe_text) can see how far
    it is from fitting; `where` names the box when there is no single width and line count to name."""

    def __init__(self, text, lines=None, font=None, max_width=None, max_lines=None, where=""):
        self.text, self.lines, self.font = text, list(lines or []), font
        self.max_width, self.max_lines = max_width, max_lines
        box = where or (f"{max_lines} line(s) of {round(max_width)} px at {font.size} px"
                        if font is not None and max_width is not None and max_lines is not None else "its box")
        excerpt = " ".join(str(text or "").split())
        excerpt = excerpt if len(excerpt) <= 80 else excerpt[:77].rsplit(" ", 1)[0] + " ..."
        super().__init__(f"Checked copy does not fit {box}: \"{excerpt}\"")


def line_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, stroke: int = 0) -> int:
    """The drawn width of one line, its outline stroke included (what the canvas actually receives)."""
    bb = draw.textbbox((0, 0), text, font=font, anchor="lt", stroke_width=stroke)
    return bb[2] - bb[0]


def _wrap_fits(draw, text, font, max_width, stroke):
    lines = wrap_text(draw, text, font, max_width - 2 * stroke)
    return lines, all(line_width(draw, ln, font, stroke) <= max_width for ln in lines)


def fit_text(draw: ImageDraw.ImageDraw, text: str, name: str, size: int, max_width: int, max_lines: int,
             min_size: int, stroke: int = 0, sentences: bool = True, weight: Optional[int] = None,
             quiet: bool = False, balance: bool = True, role: Optional[str] = None
             ) -> Tuple[List[str], ImageFont.FreeTypeFont, bool]:
    """Text fitted to a box with the font's real metrics (the shaped run: kerning and the default OpenType
    features, font_engine), so it can never run past the box (still-layout audit, 2026-10-28: a Story body cut at
    "35 meshing", a cover tagline missing). In order: wrap at the design size; step the size down by 2 px to
    `min_size`; where nothing fits, raise TextFitError (QF-23: checked copy is never shortened, no sentence, word or
    qualifier dropped and no ellipsis added; the surface is refused instead). `sentences` is kept for the callers'
    signature and permits nothing. Widths include the outline stroke. Returns (lines, font, False); a trial that
    must not raise is probe_text. `quiet`: not logged. A text that fits is broken into balanced lines (`balance`,
    2026-10-29) and a figure never breaks from its unit (glue)."""
    text = drawable(" ".join((text or "").split()), name)
    if not text:
        return [], get_font(name, size, weight=weight, role=role), False
    font = lines = None
    for s in list(range(size, min_size - 1, -2)) + ([min_size] if (size - min_size) % 2 else []) or [min_size]:
        font = field_face(text, get_font(name, s, weight=weight, role=role))   # one face for the whole field (QF-94)
        lines, ok = _wrap_fits(draw, text, font, max_width, stroke)
        if ok and len(lines) <= max_lines:
            if s != size and not quiet:
                _log.info("Text set at %dpx instead of %dpx to fit %d line(s) of %d px: %.60s", s, size, max_lines, max_width, text)
            if balance and len(lines) > 1:  # the same lines' count, the widest as narrow as it can be (2026-10-29)
                lines = balanced_wrap(draw, text, font, max_width, stroke, max_lines)
            return lines, font, False
    raise TextFitError(text, lines, font, max_width, max_lines)


def probe_text(*args, **kwargs) -> Tuple[List[str], ImageFont.FreeTypeFont, bool]:
    """fit_text as a trial (a layout choosing between permitted settings): (lines, font, overflow), where a copy
    that does not fit comes back whole, wrapped at the last size tried, with overflow True instead of raising.
    Never drawn as it is: the caller tries another permitted setting and ends on a strict fit_text."""
    try:
        return fit_text(*args, **kwargs)
    except TextFitError as error:
        return error.lines, error.font, True


def fit_line(draw: ImageDraw.ImageDraw, text: str, name: str, size: int, max_width: int, min_size: int,
             stroke: int = 0, quiet: bool = False, role: Optional[str] = None) -> Tuple[str, ImageFont.FreeTypeFont, bool]:
    """One line that fits `max_width` (fit_font returned its floor size even when the text still overflowed):
    (text, font, False), else TextFitError (fit_text)."""
    lines, font, short = fit_text(draw, text, name, size, max_width, 1, min_size, stroke=stroke, sentences=False, quiet=quiet,
                                  role=role)
    return (lines[0] if lines else ""), font, short


def cover_crop(path: Path, size: Tuple[int, int], centering: tuple[float, float] = (0.5, 0.5),
               record: Optional[dict] = None) -> Image.Image:
    """Scales and crops an image to fill `size` without distorting it: centred, or at `centering` (ImageOps.fit's, 0-1
    along each axis: the deck window rule, hero_window.deck_window), inside the hero window's clean region and the
    photograph's own content (src/photo_fitness.py). `record`: filled with the box drawn ("box", clean picture px;
    "moved": whether it left the asked fit to clear a frame; "fit", "problems", "reason": its fit record;
    "full_image": drawn whole). The fit record is also kept for the surface's own record (photo_fitness.take_grounds:
    graphics.record_contrast writes it beside the clip)."""
    from .photo_hygiene import without_caption_strip
    with Image.open(path) as im:
        from .image_presentation import fit_image, full_image
        if full_image(path):
            if record is not None:
                record["full_image"] = True
            return fit_image(im, size)
        clean, _ = without_caption_strip(ImageOps.exif_transpose(im).convert("RGBA"))
        # Freeze cycle 5 (PHOTO-02): nor does any crop show the source's own frame (photo_fitness "matte"). Where the
        # asked window holds some, the nearest window of the same shape inside the photograph's content that keeps
        # MOVE_KEEP of the asked view is taken; where none does, the asked window is drawn and its record says so.
        # Every ground's record (photo_fitness.ground_fit) is kept for the surface's record (take_grounds).
        from . import photo_fitness as pf
        analysis = pf.analysis_of(Path(path), clean)
        rec = pf.ground_fit(analysis, (int(size[0]), int(size[1])), tuple(centering))
        pf.note_ground(Path(path), size, rec)
        if record is not None:
            record.update(box=list(rec["box"]), moved=bool(rec["moved"]), fit=rec["fit"], problems=rec["problems"],
                          **({"reason": rec["reason"]} if "reason" in rec else {}))
        if rec["moved"]:
            return pf.crop(clean, rec["box"], (int(size[0]), int(size[1])))
        return ImageOps.fit(clean, size, Image.LANCZOS, centering=tuple(centering))


def is_video(path: Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_SUFFIXES


# ---------------------------------------------------------------- one unit per run (2026-10-29)
# The narration is the source of truth for a figure's unit: Richat's covers said "40+ KM" while the voice said
# "25 miles (40 km)" (production, 29 Oct). A figure drawn in the other system is redrawn in the unit the
# narration speaks, using the narration's own pair for it ("25 miles (40 km)"), so no figure is drawn that the
# fact review did not see; a figure the narration gives in one unit only is left as written. A figure drawn
# with both units puts the narration's first ("85 M (280 FT)" -> "280 FT (85 M)" when the voice says feet).
# unit token -> (dimension, system, singular, abbreviation)
_UNITS = {
    "km": ("length", "metric", "km", "km"), "kilometre": ("length", "metric", "kilometre", "km"),
    "kilometres": ("length", "metric", "kilometre", "km"), "kilometer": ("length", "metric", "kilometer", "km"),
    "kilometers": ("length", "metric", "kilometer", "km"),
    "m": ("length", "metric", "m", "m"), "metre": ("length", "metric", "metre", "m"),
    "metres": ("length", "metric", "metre", "m"), "meter": ("length", "metric", "meter", "m"),
    "meters": ("length", "metric", "meter", "m"),
    "cm": ("length", "metric", "cm", "cm"), "centimetres": ("length", "metric", "centimetre", "cm"),
    "centimeters": ("length", "metric", "centimeter", "cm"),
    "mi": ("length", "imperial", "mile", "miles"), "mile": ("length", "imperial", "mile", "miles"),
    "miles": ("length", "imperial", "mile", "miles"),
    "ft": ("length", "imperial", "ft", "ft"), "foot": ("length", "imperial", "foot", "ft"),
    "feet": ("length", "imperial", "foot", "ft"),
    "in": ("length", "imperial", "inch", "in"), "inch": ("length", "imperial", "inch", "in"),
    "inches": ("length", "imperial", "inch", "in"),
    "yd": ("length", "imperial", "yard", "yd"), "yard": ("length", "imperial", "yard", "yd"),
    "yards": ("length", "imperial", "yard", "yd"),
    "km²": ("area", "metric", "km²", "km²"), "sq km": ("area", "metric", "sq km", "sq km"),
    "square kilometres": ("area", "metric", "square kilometre", "sq km"),
    "square kilometers": ("area", "metric", "square kilometer", "sq km"),
    "sq mi": ("area", "imperial", "sq mi", "sq mi"), "square miles": ("area", "imperial", "square mile", "sq mi"),
    # freeze cycle 7 (panel 8 item 3): the area units the narration speaks that ruling 8's scope missed ("590 square
    # feet" gilded 590 alone and was signed as a bare 590); figures.AREA_PER_SQFT already converts SQ FT and SQ M
    "sq ft": ("area", "imperial", "sq ft", "sq ft"), "square feet": ("area", "imperial", "square foot", "sq ft"),
    "square foot": ("area", "imperial", "square foot", "sq ft"),
    "sq m": ("area", "metric", "sq m", "sq m"), "square metres": ("area", "metric", "square metre", "sq m"),
    "square meters": ("area", "metric", "square meter", "sq m"), "square metre": ("area", "metric", "square metre", "sq m"),
    "square meter": ("area", "metric", "square meter", "sq m"),
    "kg": ("mass", "metric", "kg", "kg"), "kilograms": ("mass", "metric", "kilogram", "kg"),
    "kilogrammes": ("mass", "metric", "kilogramme", "kg"), "tonnes": ("mass", "metric", "tonne", "tonnes"),
    "lb": ("mass", "imperial", "lb", "lb"), "lbs": ("mass", "imperial", "lb", "lb"),
    "pounds": ("mass", "imperial", "pound", "lb"), "pound": ("mass", "imperial", "pound", "lb"),
}
_UNIT_ALT = "|".join(sorted((_re_mod.escape(u) for u in _UNITS), key=len, reverse=True))
_NUM = r"\d[\d,]*(?:\.\d+)?"
# A figure: its number, an optional "+" (a floor), a space or a hyphen ("25-MILE") and its unit. "in" and "m"
# need the space or hyphen, so "5M visitors" or "in" after a number in a sentence is not read as one.
_FIGURE = _re_mod.compile(r"(?<![\w.])(?P<num>" + _NUM + r")(?P<plus>\+?)(?P<sep>[ \u00a0-]?)(?P<unit>" + _UNIT_ALT
                          + r")(?![\w²])", _re_mod.IGNORECASE)
_PAIR = _re_mod.compile(r"(?<![\w.])(?P<n1>" + _NUM + r")\s*(?P<u1>" + _UNIT_ALT + r")(?![\w²])\s*[(/]\s*(?:about\s+|or\s+"
                        r"|roughly\s+|some\s+|nearly\s+|almost\s+)?(?P<n2>" + _NUM + r")\s*(?P<u2>" + _UNIT_ALT
                        + r")(?![\w²])\s*\)?", _re_mod.IGNORECASE)


_SPAN_END = _re_mod.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:-|–|—|to|and)\s*$", _re_mod.IGNORECASE)
# A span with its one unit ("41.75 and 42 meters", "41.75–42 M", "137 to 138 FT"), and a span the narration signs
# with its conversion: "137 and 138 feet (41.75 to 42 m)", "137-138 ft (41.75-42 m)" (freeze SYS-D-2), or one pair
# per end, "between 137 feet (41.75 m) and 138 feet (42 m)" (read from two _PAIRs joined by a connective).
_SPAN_MID = r"\s*(?:-|–|—)\s*|\s+(?:to|and)\s+"
_SPAN = _re_mod.compile(r"(?<![\w.])(?P<lo>" + _NUM + r")(?P<mid>" + _SPAN_MID + r")(?P<hi>" + _NUM
                        + r")(?P<sep>[  -]?)(?P<unit>" + _UNIT_ALT + r")(?![\w²])", _re_mod.IGNORECASE)
_SPAN_PAIR = _re_mod.compile(
    r"(?<![\w.])(?P<lo1>" + _NUM + r")(?:" + _SPAN_MID + r")(?P<hi1>" + _NUM + r")(?P<s1>[  -]?)(?P<u1>"
    + _UNIT_ALT + r")(?![\w²])\s*[(/]\s*(?:about\s+|or\s+|roughly\s+|some\s+|nearly\s+|almost\s+)?(?P<lo2>" + _NUM
    + r")(?:" + _SPAN_MID + r")(?P<hi2>" + _NUM + r")(?P<s2>[  -]?)(?P<u2>" + _UNIT_ALT + r")(?![\w²])",
    _re_mod.IGNORECASE)
_SPAN_JOIN = _re_mod.compile(r"\s*(?:-|–|—|to|and)\s*", _re_mod.IGNORECASE)


def _unit_ok(sep: str, unit: str) -> bool:
    """A figure's unit is read as one only with a space or hyphen before "m" / "in" (as _figure_ok)."""
    return bool(sep) or unit.lower() not in ("m", "in")


def _span_pairs(narration: str) -> list[tuple[tuple[str, str, str], tuple[str, str, str]]]:
    """Every span the narration signs with its conversion: [((lo, hi, unit), (lo, hi, unit))], the two units of one
    dimension in the two systems."""
    from itertools import pairwise
    out = []
    for m in _SPAN_PAIR.finditer(narration or ""):
        if _unit_ok(m.group("s1"), m.group("u1")) and _unit_ok(m.group("s2"), m.group("u2")):
            out.append(((m.group("lo1"), m.group("hi1"), m.group("u1")), (m.group("lo2"), m.group("hi2"), m.group("u2"))))
    singles = list(_PAIR.finditer(narration or ""))
    for m1, m2 in pairwise(singles):
        if _SPAN_JOIN.fullmatch(narration[m1.end():m2.start()]) and _unit(m1.group("u1")) == _unit(m2.group("u1"))                 and _unit(m1.group("u2")) == _unit(m2.group("u2")):
            out.append(((m1.group("n1"), m2.group("n1"), m1.group("u1")), (m1.group("n2"), m2.group("n2"), m1.group("u2"))))
    return [(a, b) for a, b in out if _unit(a[2]) and _unit(b[2]) and _unit(a[2])[0] == _unit(b[2])[0]
            and _unit(a[2])[1] != _unit(b[2])[1]]


def _unit(token: str):
    info = _UNITS.get(" ".join(token.lower().split()))
    return info


def _figure_ok(m) -> bool:
    return bool(m.group("sep")) or m.group("unit").lower() not in ("m", "in")


def _number(raw: str) -> float:
    return float(raw.replace(",", ""))


# Freeze cycle 8 (captype item 3, panel 9 AD-*-10-units: "LBS" on the number card, "lb" on the carousel for one
# signed 13,000 lb): ONE drawn form per unit. A unit drawn as a variant of its own abbreviation (a token of _UNITS whose
# singular IS the abbreviation but which differs from it: "lbs") is drawn as that abbreviation ("lb"), in the drawn
# case. The table decides, never a topic list; a spelled unit (POUNDS, FEET) and the abbreviation itself are unchanged.
# Applied to every still surface's figure text through spoken_units (the one path every still's copy takes). The
# captions draw the narration's own words (truth: drawn == spoken) and are out of this rule's scope.
UNIT_FORM_RULE = ("one drawn form per unit per run (freeze cycle 8, captype item 3 and lander ruling R11): the run's form "
                  "for a unit is the one its narration writes (captions draw the narration and the YouTube description "
                  "quotes it, word for word); every still surface, the YouTube title and the post copy draw that form "
                  "(830 SQ MI -> 830 SQUARE MILES where the voice says square miles); a unit the narration does not "
                  "write is spelled, in the narration's metric spelling (44 M -> 44 METERS, LBS -> POUNDS)")

# Freeze cycle 8, round 11b-2 (lander ruling R11, Tunguska "OVER 830 SQUARE MILES" on the cover against "830 SQ MI" on
# the number card): the root cause was that each surface drew the unit token its own source field carried, the signed
# stat card's short form ("Est. >830 sq mi") on the number card and the badge, the prose's spelled form everywhere
# else. ONE place now decides the run's form per unit (run_unit_forms, from the narration, which the captions and the
# YouTube description draw verbatim and so cannot change), and every drawn path reads it (spoken_units, title_units).
# Trade-off order: truth (a caption is the voice's own word) > legibility (a spelled unit reads at a glance; miles has
# no abbreviation that does) > fit: every surface sets the spelled form on its own ladder (round 11b-2 renders).
_ABBREVIATED = frozenset(info[3] for info in _UNITS.values() if info[3] not in ("miles", "tonnes")) | {"mi", "lbs"}


def unit_key(token: str):
    """The unit a token writes, whatever its form: (dimension, system, abbreviation); None for no unit."""
    info = _unit(token)
    return (info[0], info[1], info[3]) if info else None


def _spelled(key, metre: bool):
    """A unit's spelled form as (singular, plural): the table's spelling of the run's convention (metre or meter, read
    from the narration), never the "-gramme" variant."""
    singulars = [i[2] for t, i in _UNITS.items() if (i[0], i[1], i[3]) == key and t not in _ABBREVIATED]
    if not singulars:
        return None
    pick = [w for w in singulars if w.endswith("re") == metre and not w.endswith("gramme")] or singulars
    singular = pick[0]
    plural = next((t for t, i in _UNITS.items() if i[2] == singular and t != singular and t not in _ABBREVIATED),
                  singular)
    return (singular, plural)


def run_unit_forms(narration: str) -> dict:
    """{unit_key: (singular, plural) or the abbreviation} for EVERY unit of the table: the run's ONE form per unit
    (UNIT_FORM_RULE). A unit the narration writes takes the narration's first form, in its own spelling; any other
    unit is spelled (legibility: a spelled unit reads at a glance), in the narration's metric spelling (metre where it
    writes "-metre", else meter)."""
    if not (narration or "").strip():
        return {}         # no narration (a caller without the run): no run form, the variant rule alone
    metre = bool(_re_mod.search(r"metres?\b", narration or "", _re_mod.IGNORECASE))
    forms: dict = {}
    for m in _FIGURE.finditer(narration or ""):
        info = _unit(m.group("unit"))
        if not info or not _figure_ok(m):
            continue
        key, token = (info[0], info[1], info[3]), " ".join(m.group("unit").lower().split())
        if key not in forms:
            forms[key] = info[3] if token in _ABBREVIATED else _spelled(key, info[2].endswith("re")) or info[3]
            if not isinstance(forms[key], str) and info[2] not in forms[key]:
                forms[key] = (info[2], next((t for t, i in _UNITS.items() if i[2] == info[2] and t != info[2]
                                             and t not in _ABBREVIATED), info[2]))
    for info in _UNITS.values():
        key = (info[0], info[1], info[3])
        if key not in forms:
            forms[key] = _spelled(key, metre) or key[2]
    return forms


def _cased(word: str, like: str) -> str:
    """`word` in the drawn token's case: capitals, a title-cased spelled unit ("Square Miles"), else as written (an
    abbreviation is never title-cased: "Km")."""
    if like.isupper():
        return word.upper()
    spelled = word not in _ABBREVIATED
    return word.title() if like[:1].isupper() and spelled else word


def unit_variants() -> dict[str, str]:
    """{variant token: its unit's one abbreviation} from _UNITS: the tokens whose singular is the abbreviation they
    differ from ("lbs" -> "lb")."""
    return {tok: info[3] for tok, info in _UNITS.items() if info[2] == info[3] and tok != info[3]}


def house_units(text: str, forms: dict | None = None) -> str:
    """`text` with each figure's (or span's) unit drawn in its one form (UNIT_FORM_RULE), keeping the drawn case:
    with `forms` (run_unit_forms), the run's form: the narration's ("830 SQ MI" -> "830 SQUARE MILES", singular for one
    and before a noun: "144-FT" -> "144-FOOT"), else the unit's spelled form ("44 M" -> "44 METERS");
    without, an abbreviation variant becomes the abbreviation ("13,000 LBS" -> "13,000 LB", "6 lbs" -> "6 lb")."""
    if not text:
        return text or ""
    variants = unit_variants()

    def one(m) -> str:
        unit = m.group("unit")
        key = unit_key(unit) if _unit_ok(m.group("sep"), unit) else None
        run_form = forms.get(key) if key and forms else None
        if isinstance(run_form, tuple) and " ".join(unit.lower().split()) not in _ABBREVIATED:
            return m.group(0)     # spelled already: the run's form (its spelling, metre or meter, is the writer's)
        if isinstance(run_form, tuple):
            num = m.groupdict().get("num") or m.groupdict().get("hi") or ""
            one_of = m.group("sep") == "-" or (num and _number(num) == 1 and not m.groupdict().get("plus"))
            form = run_form[0] if one_of else run_form[1]
        elif isinstance(run_form, str):
            form = run_form
        else:
            form = variants.get(unit.lower())
        if form is None or form == unit.lower():
            return m.group(0)
        return m.group(0)[:m.start("unit") - m.start()] + _cased(form, unit) + m.group(0)[m.end("unit") - m.start():]
    return _SPAN.sub(one, _FIGURE.sub(one, text))


def spoken_units(text: str, narration: str, lead: str | None = None) -> str:
    """_spoken_units (the narration's unit for each figure), then house_units (the run's one form per unit)."""
    return house_units(_spoken_units(text, narration, lead), run_unit_forms(narration))


def title_units(text: str, narration: str) -> str:
    """A text surface that converts no unit (the YouTube title, the post copy) in the run's one form per unit."""
    return house_units(text, run_unit_forms(narration))


def _spoken_units(text: str, narration: str, lead: str | None = None) -> str:
    """`text` (a cover line, a slide, a number card) with each figure in the unit the narration speaks for it.
    `lead` ("imperial" / "metric"; cycle 0 round 8, one lead unit per run): the run's signed scale fact's system,
    which decides a length's lead over the narration's (src/figures.py deck_lead). A figure that ends a span ("41.75
    and 42 meters") is never converted alone: its other end would stay in the other unit (a false span). A whole span
    is converted when the narration signs that span with its pair ("137 and 138 feet (41.75 to 42 m)": "between
    roughly 41.75 and 42 meters" -> "between roughly 137 and 138 feet"), both ends or neither, keeping the text's own
    connective and hedge (freeze SYS-D-2)."""
    if not text or not (narration or lead) or not _FIGURE.search(text):
        return text or ""
    narration = in_brackets(narration or "")              # a pair said aloud ("280 feet, or 85 meters,") is a pair
    spoken: Dict[str, str] = {}                           # dimension -> the system the narration speaks first
    for m in _FIGURE.finditer(narration or ""):
        info = _unit(m.group("unit"))
        if info and _figure_ok(m):
            spoken.setdefault(info[0], info[1])
    if lead in ("imperial", "metric"):
        spoken["length"] = lead
    pairs = []                                            # ((value, unit), (value, unit)) the narration gives
    for m in _PAIR.finditer(narration or ""):
        a, b = _unit(m.group("u1")), _unit(m.group("u2"))
        if a and b and a[0] == b[0] and a[1] != b[1]:
            pairs.append(((m.group("n1"), m.group("u1")), (m.group("n2"), m.group("u2"))))

    def styled(token: str, like: str, adjective: bool) -> str:
        """The narration's unit written as the drawn one was: abbreviated where it was ("KM" -> "MILES": miles
        has no abbreviation a viewer reads at a glance), singular before a noun ("25-MILE"), in its case."""
        _, _, singular, abbr = _unit(token)
        short = like.lower() in {u[3] for u in _UNITS.values()} | {"mi", "lbs"}
        if adjective:
            word = abbr if short and abbr not in ("miles", "tonnes") else singular
        else:
            word = abbr if short else " ".join(token.lower().split())
        return word.upper() if like.isupper() else word

    def in_spoken_unit(m, current: str) -> Optional[str]:
        info = _unit(m.group("unit"))
        if not info or not _figure_ok(m) or spoken.get(info[0], info[1]) == info[1]:
            return None
        if _SPAN_END.search(current[:m.start()]):         # the far end of a span: never converted alone
            return None
        value = _number(m.group("num"))
        for one, other in pairs:
            for (n, u), (n2, u2) in ((one, other), (other, one)):
                if _unit(u)[:2] + _unit(u)[3:] == info[:2] + info[3:] and _number(n) == value and _unit(u2)[1] == spoken[info[0]]:
                    sep = m.group("sep")
                    return f"{n2}{m.group('plus')}{sep}{styled(u2, m.group('unit'), sep == '-')}"
        return None

    # Both units drawn: the narration's first.
    def swap(m) -> str:
        a, b = _FIGURE.fullmatch(m.group("a")), _FIGURE.fullmatch(m.group("b"))
        ia, ib = (_unit(a.group("unit")) if a else None), (_unit(b.group("unit")) if b else None)
        if ia and ib and ia[0] == ib[0] and ia[1] != ib[1] and _figure_ok(a) and _figure_ok(b):
            dual.append(m.group(0))
            if spoken.get(ia[0]) == ib[1]:
                return f"{m.group('b')}{m.group('mid')}{m.group('a')}{m.group('end')}"
        return m.group(0)
    dual: List[str] = []
    fig = r"\d[\d,]*(?:\.\d+)?\+?[ \u00a0-]?(?:" + _UNIT_ALT + r")(?![\w²])"
    out = _re_mod.sub(r"(?<![\w.])(?P<a>" + fig + r")(?P<mid>\s*\(\s*)(?P<b>" + fig + r")(?P<end>\s*\))", swap, text,
                      flags=_re_mod.IGNORECASE)
    if dual:  # both units already drawn: only their order follows the narration ("280 FT (85 M)" stays whole)
        return out
    # A span drawn in the other system's unit: the narration's own span in its unit, whole (SYS-D-2).
    span_pairs = _span_pairs(narration)

    def span_in_spoken_unit(m) -> Optional[str]:
        info = _unit(m.group("unit"))
        if not info or not _unit_ok(m.group("sep"), m.group("unit")) or spoken.get(info[0], info[1]) == info[1]:
            return None
        lo, hi = _number(m.group("lo")), _number(m.group("hi"))
        for one, other in span_pairs:
            for (a, b, u), (a2, b2, u2) in ((one, other), (other, one)):
                if (_unit(u)[:2] + _unit(u)[3:] == info[:2] + info[3:] and (_number(a), _number(b)) == (lo, hi)
                        and _unit(u2)[1] == spoken[info[0]]):
                    sep = m.group("sep")
                    return f"{a2}{m.group('mid')}{b2}{sep}{styled(u2, m.group('unit'), sep == '-')}"
        return None
    if span_pairs:
        from .figures import truth_faults
        # a span drawn with its own conversion ("137–138 FT (41.75–42 M)") already holds both units: left whole
        dual_spans = [(d.start(), d.end()) for d in _SPAN_PAIR.finditer(text)]
        for m in reversed(list(_SPAN.finditer(text))):
            new = None if any(a < m.end() and m.start() < b for a, b in dual_spans) else span_in_spoken_unit(m)
            if new is None:
                continue
            converted = text[:m.start()] + new + text[m.end():]
            # truth: the converted span is a signed figure as drawn (its hedge too: a hedged signed lead drawn
            # without the text's own hedge is a figure_gate fault, so that span stays in its own unit)
            if len(truth_faults(converted, [narration])) <= len(truth_faults(text, [narration])):
                text = converted
    # One unit drawn, the other system's: the narration's own figure in its unit.
    current = text
    return _FIGURE.sub(lambda m: in_spoken_unit(m, current) or m.group(0), current)


# ---------------------------------------------------------------- a figure and its unit on one line (2026-10-29)
# "180 FT" broke as "180" at a line's end and "FT" at the next one's start (visual critic round 4); a figure is
# held to its unit, to a count word after it ("20,000 PEOPLE", "104 MILLION YEARS") and to a prefix before it
# ("c. 780", "AD 1200") by no-break spaces, which every wrap here keeps together.
_GLUE_WORDS = (_UNIT_ALT + r"|million|billion|thousand|hundred|years?|centuries|people|tons?|tonnes|levels?|storeys|"
               r"stories|floors|degrees|bce?|ad|ce|percent|%")
_GLUE_AFTER = _re_mod.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?\+?)((?: (?:" + _GLUE_WORDS + r")(?![\w²]))+)",
                              _re_mod.IGNORECASE)
_GLUE_BEFORE = _re_mod.compile(r"(?<![\w.])(c\.|ca\.|ad|about|~)\s+(?=\d)", _re_mod.IGNORECASE)


def glue(text: str) -> str:
    """`text` with a no-break space between each figure and its unit (and count words, and a prefix)."""
    if not text or not any(ch.isdigit() for ch in text):
        return text or ""
    out = _GLUE_AFTER.sub(lambda m: m.group(1) + m.group(2).replace(" ", NBSP), text)
    out = _GLUE_BEFORE.sub(lambda m: m.group(1) + NBSP, out)
    # Freeze cycle 5 (TEXT stream): the ONE keep-together definition (line_policy.keep_together): a hedge and its
    # figure, a date, an era, a range's far end hold too ("up / to 1,168 tonnes", "August / 1944", "1350 / BC",
    # "94 and / 104 million years" broke on real run copy). A range may still break BEFORE its joiner, the policy's
    # recorded last resort for a range too long for the line.
    from . import line_policy
    parts = out.split(" ")
    if len(parts) < 2:
        return out
    flat, owner = [], []
    for i, part in enumerate(parts):
        for piece in part.split(NBSP):
            if piece:
                flat.append(piece)
                owner.append(i)
    bonds = line_policy.keep_together(flat) - line_policy.range_seams(flat)
    first = {}
    for j, o in enumerate(owner):
        first.setdefault(o, j)
    joined = parts[0]
    for i in range(1, len(parts)):
        joined += (NBSP if parts[i] and first.get(i) in bonds else " ") + parts[i]
    return joined


# ---------------------------------------------------------------- text placed at a measured contrast (2026-10-29)
# Every light text element on a photograph is measured where it is read: its glyph colour against the brightest
# tenth (90th percentile of relative luminance) of the ring 2-10 px outside its glyphs, on the pixels as composed.
# While that ratio is under the target, an ink halo shaped like the glyphs (dilated, blurred) is raised under them
# 8% at a time, up to 95%: only as dark as that photo needs there, never a box (visual critic round 4: an even
# gradient left some lines at 3:1 over bright stone and darkened others that needed nothing). The glyph mask is kept,
# so the delivered pixels (after JPEG, or the video's film grade) are measured again with the same ring, and the
# ratio is recorded in the still's layout (still_layout) for video_qa to assert.
_RING_INNER, _RING_OUTER = 5, 21   # dilation kernels: the ring is 2..10 px outside the glyphs


def rel_luminance(rgb) -> float:
    import numpy as np
    c = np.asarray(rgb[:3], dtype=np.float64) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ np.array([0.2126, 0.7152, 0.0722]))


def contrast_ratio(a, b) -> float:
    la, lb = rel_luminance(a), rel_luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _lin(pixels):
    import numpy as np
    c = pixels.astype(np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4) @ np.array([0.2126, 0.7152, 0.0722], np.float32)


RING_PCT = 90       # the ring's ratio is its worst (100 - RING_PCT) % of pixels against the ink
GLYPH_SURROUND = 4  # px: a glyph's immediate surround, 1..this outside its ink
GLYPH_PCT = 95      # a glyph's ratio is the worst (100 - GLYPH_PCT) % of its ground: at most 5 % of it may fail
GLYPH_MIN_PX = 8    # a glyph (all of its pieces together) with fewer ink pixels than this is not judged
_CORE_MIN_PX = 30   # an eroded interior with more pixels than this gives the ink's drawn colour


def _ratios(lum, lt: float):
    """The WCAG ratio of every background luminance in `lum` against the ink luminance `lt`."""
    import numpy as np
    return (np.maximum(lum, lt) + 0.05) / (np.minimum(lum, lt) + 0.05)


def _tail(lum, lt: float, pct: float) -> float:
    """The ratio at the worse (100 - pct) % tail of `lum` against `lt`, BY THE RATIO, not by the background's
    luminance (measure sweep r7 #3): a fill mid-way between the ground's tones fails on whichever side is nearer to
    it, so the pixels are ranked by their ratio, whatever the fill's luminance and the ground's order. Between the two
    pixels the percentile falls on, the luminance is interpolated when both are on one side of the fill (the same
    value the luminance percentile gives for a ground all on one side, as before), else the ratio."""
    import numpy as np
    lum = np.asarray(lum, np.float64)
    r = _ratios(lum, lt)
    n = len(r)
    pos = (n - 1) * (100 - pct) / 100.0
    lo = int(np.floor(pos))
    hi = min(lo + 1, n - 1)
    order = np.argpartition(r, (lo, hi)) if n > 1 else np.zeros(1, int)
    i, j, f = order[lo], order[hi], pos - lo
    if (lum[i] >= lt) == (lum[j] >= lt):
        mid = float(lum[i] + (lum[j] - lum[i]) * f)
        return (max(mid, lt) + 0.05) / (min(mid, lt) + 0.05)
    return float(r[i] + (r[j] - r[i]) * f)


def _ink_lum(lum, mask, fill=None) -> float | None:
    """The luminance of the ink AS DRAWN on `lum` (`mask`: its glyph mask, 0..255, the same shape): the median of the
    eroded interior when it has more than _CORE_MIN_PX pixels, else of the fully covered pixels, else `fill`'s
    luminance, else None. Antialiased edge pixels are blends of ink and ground, never the ink's colour, so they are
    not read as ink (measure sweep r7 #23: the opaque core is the ink)."""
    import cv2
    import numpy as np
    g = (mask > 127).astype(np.uint8)
    inner = cv2.erode(g, np.ones((3, 3), np.uint8)) > 0
    if int(inner.sum()) > _CORE_MIN_PX:
        return float(np.median(lum[inner]))
    full = mask >= 250
    if full.any():
        return float(np.median(lum[full]))
    if fill is not None:
        return rel_luminance(fill)
    return None


def ring_contrast(rgb, mask, origin=(0, 0), fill=None, light: bool = True, ink_fallback=None,
                  exclude=None) -> float | None:
    """WCAG ratio of one text element on `rgb` (H x W x 3 uint8 array), UNROUNDED: the glyphs' colour (`fill`, or,
    None, the ink as drawn on these pixels, _ink_lum, with `ink_fallback` where none of it is readable) against the
    worst (100 - RING_PCT) % of the ring 2-10 px outside the glyphs, judged by the ratio (_tail) whatever the fill's
    luminance; `light` is kept for the callers and decides nothing. `mask`: the element's glyph mask (uint8, 0/255)
    with its top-left at `origin`. None when the ring has too few pixels (the element is off the canvas) or no ink
    colour is known (measure sweep r7 #9: never rel_luminance(None)). `exclude` (bool, `mask`'s shape; None: nothing):
    pixels that are not the element's ground (a map label's own marker and leader, freeze cycle 8 maps16 M4), left
    out of the ring."""
    import cv2
    import numpy as np
    ox, oy = int(origin[0]), int(origin[1])
    h, w = mask.shape
    reg = rgb[max(0, oy):max(0, oy + h), max(0, ox):max(0, ox + w)]
    m = mask[max(0, -oy):max(0, -oy) + reg.shape[0], max(0, -ox):max(0, -ox) + reg.shape[1]]
    g = (m > 127).astype(np.uint8)
    ring = cv2.dilate(g, np.ones((_RING_OUTER, _RING_OUTER), np.uint8)) - cv2.dilate(g, np.ones((_RING_INNER, _RING_INNER), np.uint8))
    if exclude is not None:
        ring[np.asarray(exclude, bool)[max(0, -oy):max(0, -oy) + reg.shape[0], max(0, -ox):max(0, -ox) + reg.shape[1]]] = 0
    bg = reg[ring > 0]
    if len(bg) < 50:
        return None
    if fill is not None:
        lt = rel_luminance(fill)
    else:
        lum = np.zeros(reg.shape[:2], np.float32)
        lum[g > 0] = _lin(reg[g > 0])        # only the ink's pixels are read (_ink_lum)
        got = _ink_lum(lum, m, ink_fallback)
        if got is None:
            return None
        lt = got
    return _tail(_lin(bg), lt, RING_PCT)


def glyph_parts(mask, masks=None, origin=(0, 0), surround_from: int = 1, with_band: bool = False):
    """The glyphs of one text element as glyph_contrast judges them: [(cluster, ink index, surround index, core,
    box)] in `mask`'s frame (flat indices into it; `core` the glyph's own mask values over `box` (x0, y0, x1, y1)).
    `mask`: the element's glyph mask (uint8 0..255) with its top-left at `origin`; `masks`: font_engine.glyph_masks on
    the canvas: the drawn ink partitioned by the SHAPING (each ink pixel to the glyph(s) whose own mask covers it at
    least half, else to the glyph covering it most), so touching letters stay apart (round 4); None: one glyph per
    8-connected component of the ink (text whose shaping is not known: a mask libass drew, a name drawn into a map's
    base). All the pieces of one shaped glyph (an i's dot, a detached serif, an antialiasing speck) are judged
    TOGETHER (measure sweep r7 #11: an 8 px speck judged alone forced a maximum treatment on the whole name); a glyph
    of fewer than GLYPH_MIN_PX ink pixels is not judged. The surround is 1..GLYPH_SURROUND px outside the glyph,
    every pixel any glyph's ink touches excluded. `surround_from` (px, default 1): where the surround starts outside
    the drawn coverage (the caption gate starts it at 2: video_qa.CAPTION_SURROUND_FROM, lander ruling 2026-11-28):
    every pixel nearer than that to ANY glyph's coverage is left out of the surround (between two letters a few px
    apart every gap pixel is the first px of one of them). `with_band`: a sixth element, the glyph's own first-px band
    (its 1..4 px surround nearer than `surround_from` to its own coverage and to no other glyph's): the guard's band."""
    import cv2
    import numpy as np
    H, W = mask.shape
    ink = mask > 127
    touched = mask > 0
    groups = []
    if masks:
        ox, oy = int(origin[0]), int(origin[1])
        best = np.zeros((H, W), np.uint8)          # the highest coverage so far, and the glyph that has it (the
        owner = np.zeros((H, W), np.int32)          # first on a tie, as an argmax over the glyphs would choose)
        placed = []
        for i, (_, (gx0, gy0, _gx1, _gy1), gmask) in enumerate(masks):
            mm = np.asarray(gmask)
            sx0, sy0 = gx0 - ox, gy0 - oy
            X0, Y0, X1, Y1 = max(0, sx0), max(0, sy0), min(W, sx0 + mm.shape[1]), min(H, sy0 + mm.shape[0])
            if X1 <= X0 or Y1 <= Y0:
                placed.append(None)
                continue
            sub = mm[Y0 - sy0:Y1 - sy0, X0 - sx0:X1 - sx0]
            more = sub > best[Y0:Y1, X0:X1]
            best[Y0:Y1, X0:X1][more] = sub[more]
            owner[Y0:Y1, X0:X1][more] = i
            placed.append((X0, Y0, X1, Y1, sub > 127))
        for i, (cluster, _box, _m) in enumerate(masks):
            if placed[i] is not None:
                X0, Y0, X1, Y1, own = placed[i]
                local = ink[Y0:Y1, X0:X1] & (((owner[Y0:Y1, X0:X1] == i) & (best[Y0:Y1, X0:X1] > 0)) | own)
                groups.append((cluster, X0, Y0, local))
        stray = ink & (best == 0)      # ink no glyph's own raster covers: judged by its components, never dropped
        if stray.any():
            groups += _components(stray, -1)
    else:
        groups = _components(ink)
    k = np.ones((2 * GLYPH_SURROUND + 1, 2 * GLYPH_SURROUND + 1), np.uint8)
    near_k = np.ones((2 * (int(surround_from) - 1) + 1,) * 2, np.uint8) if surround_from > 1 else None
    near_any = lab = None
    if near_k is not None:
        near_any = cv2.dilate(touched.astype(np.uint8), near_k) > 0
        lab = cv2.connectedComponents(touched.astype(np.uint8), connectivity=8)[1]
    out = []
    for cluster, gx, gy, part in groups:
        if int(part.sum()) < GLYPH_MIN_PX:
            continue
        ys, xs = np.nonzero(part)
        ys, xs = ys + gy, xs + gx
        y0, y1 = max(0, ys.min() - GLYPH_SURROUND - 1), min(H, ys.max() + GLYPH_SURROUND + 2)
        x0, x1 = max(0, xs.min() - GLYPH_SURROUND - 1), min(W, xs.max() + GLYPH_SURROUND + 2)
        c = np.zeros((y1 - y0, x1 - x0), bool)
        c[ys - y0, xs - x0] = True
        full = (cv2.dilate(c.astype(np.uint8), k) > 0) & ~touched[y0:y1, x0:x1]
        ring, band = full, None
        if near_k is not None:   # the first surround_from - 1 px outside any coverage are not a surround
            close = near_any[y0:y1, x0:x1]
            ring = full & ~close
            if with_band:
                lb, tb = lab[y0:y1, x0:x1], touched[y0:y1, x0:x1]
                own = np.isin(lb, np.unique(lb[c & tb])) & tb
                other = cv2.dilate((tb & ~own).astype(np.uint8), near_k) > 0
                band = full & close & ~other
        ry, rx = np.nonzero(ring)
        row = (int(cluster), ys * W + xs, (ry + y0) * W + rx + x0,
               np.where(c, mask[y0:y1, x0:x1], 0).astype(np.uint8), (int(x0), int(y0), int(x1), int(y1)))
        if with_band:
            by, bx = np.nonzero(band) if band is not None else (np.zeros(0, int), np.zeros(0, int))
            row = row + ((by + y0) * W + bx + x0,)
        out.append(row)
    return out


def _components(ink, cluster=None):
    """[(cluster, x0, y0, local mask)]: the 8-connected components of `ink`, each in its own box (`cluster`: the
    cluster every one is given; None: its component index)."""
    import cv2
    import numpy as np
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    out = []
    for j in range(1, n):
        x, y, w, h = (int(v) for v in stats[j, :4])
        out.append((j - 1 if cluster is None else cluster, x, y, lab[y:y + h, x:x + w] == j))
    return out


def glyph_contrast(rgb, mask, origin=(0, 0), fill=None, *, drawn: bool = True, parts=None,
                   surround_from: int = 1, edge_pct: float | None = None,
                   exclude=None) -> tuple[float | None, dict[str, Any]]:
    """THE per-glyph contrast of a text element, for all text (measure sweep r7 #4: the ring 2-10 px out passed a
    striped ground at 16.60 while the worst glyph read 4.38): (the worst glyph's ratio, UNROUNDED, or None when no
    glyph is measurable; detail). `rgb` (H x W x 3 uint8) and `mask` (the element's glyph mask, its top-left at
    `origin`) as ring_contrast; `parts`: glyph_parts in `mask`'s frame (the shaped glyphs; None: the ink's connected
    components). One rule read two ways, each glyph scored at the worst (100 - GLYPH_PCT) % of its ground BY THE
    RATIO (_tail, any fill):
    - `drawn` False, PLANNED: `rgb` is the ground the glyphs are drawn on, with every layer the element draws under
      them (halo, shadow, stroke). A glyph scores the lower of the fill's ratio against the ground UNDER its own ink
      and against under-ink plus its surround (1..GLYPH_SURROUND px): no more than 5 % of a glyph's ink may sit on
      ground that fails, whatever a feature's width, angle or offset. The fill is the ink: its opaque core is drawn
      in exactly that colour.
    - `drawn` True, DELIVERED: `rgb` has the text on it, so the ground under the ink is covered. A glyph scores its
      ink AS DRAWN (_ink_lum of its own pixels: measure sweep r7 #13, the fill never stands in for the ink) against
      its surround; `fill` only where a glyph has no readable core.
    `surround_from` (glyph_parts) and `edge_pct` (drawn only; the caption gate's guard, lander ruling 2026-11-28): with
    the surround starting past the glyph's first px, that first px band (1 px outside the glyph, never a touched
    pixel) is still judged, at its `edge_pct` percentile by the ratio: a halo or outline as wide as the band itself
    lifts the whole band and fails, while the few pixels an encode lights there do not. `exclude` (ring_contrast): left
    out of every glyph's surround and band."""
    import numpy as np
    ox, oy = int(origin[0]), int(origin[1])
    h, w = mask.shape
    detail: dict[str, Any] = {"glyphs": 0}
    guard = drawn and edge_pct is not None and surround_from > 1
    if parts is None:
        parts = glyph_parts(mask, surround_from=surround_from, with_band=guard)
    if not parts:
        return None, detail
    bands = [q[5] for q in parts] if guard and len(parts[0]) > 5 else []
    parts = [q[:5] for q in parts]
    if exclude is not None:      # freeze cycle 8 (maps16 M4): a map label's own marker is not its ground
        ex = np.asarray(exclude, bool).reshape(-1)
        parts = [(c_, u_, np.asarray(r_)[~ex[np.asarray(r_, np.int64)]], co_, b_) for c_, u_, r_, co_, b_ in parts]
        bands = [np.asarray(b_)[~ex[np.asarray(b_, np.int64)]] for b_ in bands]
    lum = np.full((h, w), np.nan, np.float32)
    ry0, rx0 = max(0, oy), max(0, ox)
    reg = rgb[ry0:max(0, oy + h), rx0:max(0, ox + w)]
    if reg.size:
        # the luminance only where a glyph reads it (its ink and surround: most of a plate's crop is halo room)
        need = np.zeros(h * w, bool)
        for _c, under_i, ring_i, _core, _box in parts:
            need[under_i] = True
            need[ring_i] = True
        for b in bands:
            need[b] = True
        need = need.reshape(h, w)[ry0 - oy:ry0 - oy + reg.shape[0], rx0 - ox:rx0 - ox + reg.shape[1]]
        view = lum[ry0 - oy:ry0 - oy + reg.shape[0], rx0 - ox:rx0 - ox + reg.shape[1]]
        view[need] = _lin(reg[need])
    flat = lum.reshape(-1)
    lt_fill = rel_luminance(fill) if fill is not None else None
    worst = None
    for gi, (cluster, under_i, ring_i, core, (x0, y0, x1, y1)) in enumerate(parts):
        under, ring = flat[under_i], flat[ring_i]
        under, ring = under[~np.isnan(under)], ring[~np.isnan(ring)]
        if drawn:
            sub = lum[y0:y1, x0:x1]
            known = ~np.isnan(sub)
            lt = _ink_lum(np.where(known, sub, 0.0), np.where(known, core, 0), fill) if known.any() else lt_fill
            if len(ring) == 0 and bands:   # no surround past the first px (letters packed close): judge the first
                ring = flat[bands[gi]]     # px band at the surround's own percentile, as the 1-4 px surround did
                ring = ring[~np.isnan(ring)]
                if len(ring) == 0:   # neither: the letter has no ground to be read on; with the caption gate's guard
                    detail.setdefault("unmeasurable", []).append(   # on it is reported, never skipped (re-review
                        {"x": int(ox + (under_i % w).min()), "px": len(under_i), "cluster": int(cluster)})   # 2)
            if lt is None or len(ring) == 0:
                continue
            r = _tail(ring, lt, GLYPH_PCT)
            if bands:   # the first px band only (the surround minus the surround from surround_from px)
                near = flat[bands[gi]]
                near = near[~np.isnan(near)]
                if len(near):
                    edge = _tail(near, lt, edge_pct)
                    if edge < r:
                        r = edge
                        detail["edge_band"] = detail.get("edge_band", 0) + 1
        else:
            if lt_fill is None or len(under) == 0:
                continue
            r = min(_tail(under, lt_fill, GLYPH_PCT), _tail(np.concatenate([under, ring]), lt_fill, GLYPH_PCT))
        detail["glyphs"] += 1
        if worst is None or r < worst:
            worst = r
            detail.update(worst_glyph_x=int(ox + (under_i % w).min()), worst_glyph_px=len(under_i),
                          worst_glyph_cluster=int(cluster))
    return worst, detail


def text_contrast_detail(rgb, mask, origin=(0, 0), fill=None, parts=None, surround_from: int = 1,
                         edge_pct: float | None = None) -> tuple[float | None, dict[str, Any]]:
    """text_contrast's ratio with glyph_contrast's detail beside it ("unmeasurable": the letters with neither a
    surround nor a first-px band of their own, which the caption gate fails closed on, re-review ruling 2)."""
    g, detail = glyph_contrast(rgb, mask, origin, fill, drawn=True, parts=parts, surround_from=surround_from,
                               edge_pct=edge_pct)
    vals = [v for v in (ring_contrast(rgb, mask, origin, None, ink_fallback=fill), g) if v is not None]
    return (min(vals) if vals else None), detail


def text_contrast(rgb, mask, origin=(0, 0), fill=None, parts=None, surround_from: int = 1,
                  edge_pct: float | None = None, exclude=None) -> float | None:
    """A drawn text element's ratio on the delivered pixels `rgb`, UNROUNDED: the lower of its ring (ring_contrast,
    the ink as drawn) and its worst glyph (glyph_contrast, delivered). For an element measured without a TextPlate
    (a mask libass drew, a name drawn into a map's base, plates joined into one figure); TextPlate.measure is this
    with its shaped glyphs. `fill`: the drawn colour, used only where the ink has no readable core."""
    vals = [ring_contrast(rgb, mask, origin, None, ink_fallback=fill, exclude=exclude),
            glyph_contrast(rgb, mask, origin, fill, drawn=True, parts=parts, surround_from=surround_from,
                           edge_pct=edge_pct, exclude=exclude)[0]]
    vals = [v for v in vals if v is not None]
    return min(vals) if vals else None


def _draw_tracked(d: ImageDraw.ImageDraw, xy, text: str, font, fill, anchor: str = "la", track: float = 0,
                  stroke: int = 0, stroke_fill=None, features=None) -> Tuple[int, int, int, int]:
    """d.text with letter spacing `track` (px between letters, kerning kept: one shaped run, font_engine.draw_run)
    and OpenType `features` (None: font_engine.default_features); returns the drawn box (stroke included)."""
    return draw_run(d, xy, text, font, fill, anchor, track, stroke, stroke_fill, features)


def tracked_width(text: str, font, track: float = 0, features=None) -> float:
    """The advance _draw_tracked draws `text` at: the shaped run, kerned, plus `track` between its letters."""
    return shape(text, font, track, features).advance


def cap_height(font) -> int:
    """The font's cap height in px (the top of "H" above its baseline)."""
    return -font.getbbox("H", anchor="ls")[1]


def full_halo_pad(halo_px) -> int:
    """The crop pad that holds a whole halo of spread `halo_px`: the halo is a dilation by halo_px | 1, then a
    Gaussian blur of sigma 0.55 * halo_px, so its tail runs to about k / 2 + 3.5 sigma = 2.425 * halo_px past the
    glyphs (freeze panel 2026-11-04: the default pad, halo_px + 16, cut it at about 1.8 sigma, still 4-5% of full,
    and that cut read as a stepped rectangle round a label on a near-white photo). 4 px more for the rounding."""
    import math
    return math.ceil(2.425 * float(halo_px or 0)) + 4


def _halo_step() -> float:
    """The system's halo step (brand_system halo.step), read now."""
    from .brand_system import tok
    return float(tok("halo.step"))


def whole_px(dy: float) -> bool:
    """Whether a shift of `dy` px is a whole number of pixels (drawn as the resting pixels elsewhere)."""
    from .moving_text import STILL
    return abs(dy - round(dy)) < STILL


class TextPlate:
    """One text element planned on its background: glyph masks, the ink halo it needs and the ratio measured on
    the composed pixels. `draw(im)` composites it (also at a partial `alpha` or shifted `dy`, for animation);
    `measure(im)` re-measures it on the delivered pixels. `halo_pad` (opt-in, full_halo_pad): crop the plate wide
    enough for the whole halo and round its alpha, so no rectangle shows where the crop ends; None keeps the
    original crop (halo_px + 16) and truncation, byte for byte."""

    def __init__(self, text, font, fill, xy, anchor, track, stroke, stroke_fill, halo_px, shadow, size,
                 halo_pad=None, features=None):
        import numpy as np
        font = field_face(text, font)      # a plate built straight from a brand font records the face it draws in
        self.text, self.font, self.fill, self.xy, self.anchor = text, font, tuple(fill[:3]), xy, anchor
        self.features = resolve_features(text, features)   # the run's features, resolved once for every pass
        self.track, self.stroke, self.stroke_fill, self.shadow = track, stroke, stroke_fill, shadow
        self.light = rel_luminance(self.fill) > 0.3
        self.halo, self.contrast, self.contrast_unaided, self.halo_mask = 0.0, None, None, None
        self._halo_q = round if halo_pad is not None else int    # how the halo's alpha is quantised
        self._canvas, self._parts, self._glyph_masks = tuple(size), None, None
        m = Image.new("L", size, 0)
        _draw_tracked(ImageDraw.Draw(m), xy, text, font, 255, anchor, track, features=self.features)
        full = m
        if stroke:
            full = Image.new("L", size, 0)
            _draw_tracked(ImageDraw.Draw(full), xy, text, font, 255, anchor, track, stroke, 255, self.features)
        bb = full.getbbox()
        self.empty = bb is None
        if self.empty:
            self.origin, self.box, self.glyphs, self.full = (0, 0), (0, 0, 0, 0), None, None
            return
        pad = int(halo_pad) if halo_pad is not None else int(halo_px or 0) + 16
        x0, y0 = max(0, bb[0] - pad), max(0, bb[1] - pad)
        x1, y1 = min(size[0], bb[2] + pad), min(size[1], bb[3] + pad)
        self.origin, self.box = (x0, y0), tuple(int(v) for v in bb)
        self.glyphs = np.asarray(m.crop((x0, y0, x1, y1)))
        self.full = full.crop((x0, y0, x1, y1))
        if halo_px:
            import cv2
            from PIL import ImageFilter
            k = int(halo_px) | 1
            grown = cv2.dilate((np.asarray(self.full) > 127).astype(np.uint8) * 255, np.ones((k, k), np.uint8))
            self.halo_mask = Image.fromarray(grown).filter(ImageFilter.GaussianBlur(halo_px * 0.55))

    def glyph_parts(self):
        """The plate's shaped glyphs in its crop's frame (typography.glyph_parts over font_engine.glyph_masks): made
        once per plate, so every halo trial and every re-measure of it reads the same partition."""
        if self._parts is None:
            self._parts = [] if self.empty else glyph_parts(self.glyphs, self._shaped() or None, self.origin)
        return self._parts

    def _shaped(self) -> list[tuple[int, tuple[int, int, int, int], Any]]:
        """font_engine.glyph_masks of the plate, rasterised once; a plate shifted by a fraction reads its resting
        plate's, moved by whole pixels."""
        of = getattr(self, "_of", None)
        if of is not None:
            dx, dy = self.origin[0] - of[0].origin[0], self.origin[1] - of[0].origin[1]
            return [(c, (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy), m) for c, b, m in of[0]._shaped()]
        if self._glyph_masks is None:
            from .font_engine import glyph_masks
            self._glyph_masks = glyph_masks(self._canvas, self.xy, self.text, self.font, self.anchor, self.track,
                                            self.features)
        return self._glyph_masks

    def under(self, base: Image.Image, halo: float) -> Image.Image:
        """What the glyphs are read against on `base` (an RGBA crop at the plate's origin): every layer the element
        draws under its glyphs (the halo at `halo`, the shadow, the stroke, which then fills the glyphs' place too)
        without the glyphs' own fill."""
        return self._layer(base, halo, glyphs=False)

    def judged(self, base: Image.Image, halo: float) -> float | None:
        """The element's PLANNED ratio on `base` (an RGBA crop at the plate's origin) at `halo`, UNROUNDED: the
        lower of its ring on the composed pixels (the ink as drawn) and its worst glyph (glyph_contrast, planned,
        on `under`). None when neither is measurable."""
        import numpy as np
        composed = np.asarray(self._layer(base, halo).convert("RGB"))
        # round 7 (integration: a label planned to 7.0 measured 6.99 as delivered): the worst glyph is read on the
        # composed pixels too (`measure`'s delivered reading), so a plan never passes what the frame then fails
        vals = [ring_contrast(composed, self.glyphs, (0, 0), None, self.light, ink_fallback=self.fill),
                glyph_contrast(np.asarray(self.under(base, halo).convert("RGB")), self.glyphs, (0, 0), self.fill,
                               drawn=False, parts=self.glyph_parts())[0],
                glyph_contrast(composed, self.glyphs, (0, 0), self.fill, drawn=True, parts=self.glyph_parts())[0]]
        vals = [v for v in vals if v is not None]
        return min(vals) if vals else None

    def _layer(self, base: Image.Image, halo: float, alpha: float = 1.0, glyphs: bool = True) -> Image.Image:
        """The element composed over `base` (an RGBA crop at the plate's origin); `glyphs` False: without the
        glyphs' fill (a stroke is still drawn, filling their place in its own colour)."""
        out = base
        if halo > 0 and self.halo_mask is not None:
            from .brand import INK
            ink = Image.new("RGBA", base.size, INK + (255,))
            q = self._halo_q
            ink.putalpha(self.halo_mask.point(lambda v: q(v * halo * alpha)))
            out = Image.alpha_composite(out, ink)
        if self.shadow:
            out = Image.alpha_composite(out, self._overlay("shadow", base.size, alpha))
        if not glyphs and not self.stroke:
            return out
        return Image.alpha_composite(out, self._overlay("stroke" if not glyphs else "text", base.size, alpha))

    def _overlay(self, kind: str, size, alpha: float) -> Image.Image:
        """One of the element's RGBA layers over its crop ("shadow", "text", or "stroke": the stroke filling the
        glyphs' place), the same for every halo, so it is drawn once per plate at full strength and kept."""
        key = (kind, tuple(size), alpha)
        cache = self.__dict__.setdefault("_overlays", {})
        if key in cache:
            return cache[key]
        from PIL import ImageFilter
        loc = (self.xy[0] - self.origin[0], self.xy[1] - self.origin[1])
        lay = Image.new("RGBA", size, (0, 0, 0, 0))
        if kind == "shadow":
            if self.light:
                shadow_col = (0, 0, 0, int(180 * alpha))
                s_dy, s_blur = 3, 4
            else:
                shadow_col = (255, 255, 255, int(140 * alpha))
                s_dy, s_blur = 1, 2
            _draw_tracked(ImageDraw.Draw(lay), (loc[0], loc[1] + s_dy), self.text, self.font, shadow_col,
                          self.anchor, self.track, self.stroke, shadow_col, self.features)
            lay = lay.filter(ImageFilter.GaussianBlur(s_blur))
        else:
            sf = self.stroke_fill
            if sf is not None and len(sf) == 3:
                sf = tuple(sf) + (255,)
            if kind == "stroke":
                sf = sf if sf is not None else self.fill + (255,)
                _draw_tracked(ImageDraw.Draw(lay), loc, self.text, self.font, sf, self.anchor, self.track,
                              self.stroke, sf, self.features)
            else:
                _draw_tracked(ImageDraw.Draw(lay), loc, self.text, self.font, self.fill + (255,), self.anchor,
                              self.track, self.stroke, sf, self.features)
            if alpha < 1.0:
                lay.putalpha(lay.getchannel("A").point(lambda v: int(v * alpha)))
        if alpha == 1.0:
            cache[key] = lay
        return lay

    def _crop(self, im: Image.Image, dy: float = 0) -> Image.Image:
        h, w = self.glyphs.shape
        return im.convert("RGBA").crop((self.origin[0], self.origin[1] + round(dy), self.origin[0] + w,
                                        self.origin[1] + round(dy) + h))

    def solve(self, im: Image.Image, target: float, min_halo: float = 0.0, max_halo: float = 0.95) -> "TextPlate":
        """The least halo (in 8% steps from `min_halo`) at which the element, judged ring AND glyph by glyph
        (`judged`: measure sweep r7 #4), measures `target`. `contrast` is that ratio UNROUNDED (a record may round
        it for display); `contrast_unaided` the same judgement on the bare ground, the fill as the ink."""
        import numpy as np
        if self.empty:
            return self
        base = self._crop(im)
        rgb = np.asarray(base.convert("RGB"))
        unaided = [ring_contrast(rgb, self.glyphs, (0, 0), self.fill, self.light),
                   glyph_contrast(rgb, self.glyphs, (0, 0), self.fill, drawn=False, parts=self.glyph_parts())[0]]
        unaided = [v for v in unaided if v is not None]
        self.contrast_unaided = min(unaided) if unaided else None
        halo = min_halo if self.halo_mask is not None else 0.0
        r = self.judged(base, halo)
        while self.light and self.halo_mask is not None and r is not None and r < target and halo < max_halo:
            halo = min(max_halo, halo + _halo_step())   # the system's halo.step (tokens sweep #8: 0.08 was fixed)
            r = self.judged(base, halo)
        self.halo, self.contrast = round(halo, 2), r
        return self

    def shifted(self, dx: float, dy: float) -> "TextPlate":
        """This plate at another place: its crop, ink box and baseline moved together (rc90: a map name that moved its
        crop but not `xy` faded in at its resting place, cut by the moved crop). A whole-pixel shift is the same
        pixels elsewhere; a fraction is drawn, and measured, on the resting glyphs moved by it (moving_text)."""
        import copy
        from .moving_text import STILL, Move
        of = getattr(self, "_of", None)
        if of is not None:
            return of[0].shifted(of[1].dx + dx, of[1].dy + dy)
        ix, iy = round(dx), round(dy)
        q = copy.copy(self)
        q.origin = (self.origin[0] + ix, self.origin[1] + iy)
        q.box = (self.box[0] + ix, self.box[1] + iy, self.box[2] + ix, self.box[3] + iy)
        q.xy = (self.xy[0] + ix, self.xy[1] + iy)
        q._overlays, q._moving, q._glyph_masks = {}, {}, None
        fx, fy = dx - ix, dy - iy
        if self.empty or (abs(fx) < STILL and abs(fy) < STILL):
            return q
        import numpy as np
        q._of = (self, Move(dx, dy))
        got, at = self.moving("text").at(Move(dx, dy))
        glyphs = Image.new("L", (self.glyphs.shape[1], self.glyphs.shape[0]), 0)
        glyphs.paste(Image.fromarray(got), (at[0] - q.origin[0], at[1] - q.origin[1]))
        q.glyphs, q._parts = np.asarray(glyphs), None
        return q

    def stepped(self, twin: "TextPlate", f: float) -> "TextPlate":
        """This plate a share `f` of the way to its stepped-back `twin` (the same words in another fill): one plate,
        its fill and halo between the two, never one drawn see-through over the other (rc90: at half way the pair
        covered 75 % of the ground, so the words went dark and came back). A twin in the same fill is this plate."""
        import copy
        from .moving_text import mix
        if f <= 0.001 or self.empty or tuple(twin.fill) == tuple(self.fill):
            return self
        if f >= 0.999:
            return twin
        self.__dict__.setdefault("_moving", {})       # shared: the masks do not depend on the fill
        q = copy.copy(self)
        q.fill = mix(self.fill, twin.fill, f)
        q.halo = self.halo + (twin.halo - self.halo) * f
        q._overlays = {}
        return q

    def moving(self, kind: str) -> Any:
        """One of the plate's resting masks ready to be moved (moving_text.Mask): "text", "stroke", "halo", "shadow";
        prepared once per plate."""
        from .moving_text import Mask
        masks = self.__dict__.setdefault("_moving", {})
        if kind not in masks:
            src: Any = (self.glyphs if kind == "text" else self.full if kind == "stroke" else self.halo_mask
                        if kind == "halo" else self._overlay("shadow", self.full.size, 1.0).getchannel("A"))
            masks[kind] = Mask(src, self.origin, soft=kind in ("halo", "shadow"))
        return masks[kind]

    def draw_moved(self, im: Image.Image, alpha: float, move: "Move") -> Image.Image:
        """draw() with the element moved by any fraction of a pixel and scaled (moving_text.Move): its held plate, halo,
        shadow, stroke and glyphs under one transform of their resting pixels, on `im` itself (changed in place and
        returned). A Move of nothing is draw()."""
        from .moving_text import lay
        if self.empty or alpha <= 0:
            return im
        of = getattr(self, "_of", None)
        if of is not None:
            from dataclasses import replace
            return of[0].draw_moved(im, alpha, replace(move, dx=move.dx + of[1].dx, dy=move.dy + of[1].dy))
        if move.still:
            return self.draw(im, alpha)
        backing = getattr(self, "backing", None)
        if backing is not None:
            im = backing.draw_moved(im, alpha, move)
        if self.halo > 0 and self.halo_mask is not None:
            from .brand import INK
            lay(im, INK, *self.moving("halo").at(move), self.halo * alpha)
        if self.shadow:
            lay(im, (0, 0, 0) if self.light else (255, 255, 255), *self.moving("shadow").at(move), alpha)
        if self.stroke:
            lay(im, self.stroke_fill if self.stroke_fill is not None else self.fill, *self.moving("stroke").at(move),
                alpha)
        lay(im, self.fill, *self.moving("text").at(move), alpha)
        return im

    def draw(self, im: Image.Image, alpha: float = 1.0, dy: float = 0) -> Image.Image:
        """`im` with the element composited (its halo at the solved strength), faded by `alpha`, moved `dy` px (a
        fraction through draw_moved). A label on a held plate (plan_label) draws its share of the plate first, at the
        same `alpha` and `dy`: the plate fades and rises with the label's own motion curve (operator ruling 2,
        2026-11-17)."""
        if self.empty or alpha <= 0:
            return im
        if getattr(self, "_of", None) is not None or not whole_px(dy):
            from .moving_text import Move
            return self.draw_moved(im.copy(), alpha, Move(dy=dy))
        dy = round(dy)
        backing = getattr(self, "backing", None)
        if backing is not None:
            im = backing.draw(im, alpha, dy)
        mode = im.mode
        rgba = im.convert("RGBA")
        rgba.paste(self._layer(self._crop(rgba, dy), self.halo, alpha), (self.origin[0], self.origin[1] + dy))
        return rgba if mode == "RGBA" else rgba.convert(mode)

    def draw_halo(self, im: Image.Image, alpha: float = 1.0, dy: float = 0) -> Image.Image:
        """Only the element's ink halo (for text whose glyphs change frame to frame, as a count-up's digits: the
        halo of the final value, drawn under each frame's figure)."""
        if self.empty or alpha <= 0 or self.halo <= 0 or self.halo_mask is None:
            return im
        from .brand import INK
        mode = im.mode
        rgba = im.convert("RGBA")
        base = self._crop(rgba, dy)
        ink = Image.new("RGBA", base.size, INK + (255,))
        q = self._halo_q
        ink.putalpha(self.halo_mask.point(lambda v: q(v * self.halo * alpha)))
        rgba.paste(Image.alpha_composite(base, ink), (self.origin[0], self.origin[1] + round(dy)))
        return rgba if mode == "RGBA" else rgba.convert(mode)

    def measure(self, im: Image.Image) -> Optional[float]:
        """The element's ratio on the delivered pixels `im`, UNROUNDED (text_contrast with the plate's shaped glyphs):
        the lower of the same ring and the worst glyph against its surround, the ink as it came out (measure sweep
        r7 #13: never the intended fill in its place; the fill only where a glyph has no readable core)."""
        import numpy as np
        if self.empty:
            return None
        return text_contrast(np.asarray(im.convert("RGB")), self.glyphs, self.origin, self.fill, self.glyph_parts())

    def measure_ring(self, im: Image.Image) -> float | None:
        """The element's ring alone on `im`, UNROUNDED: ONLY for a tile read at a thumbnail's scale and blown back up
        (the profile grid at 124 px, the YouTube feed at 168 px), where a glyph's stroke and its 1..GLYPH_SURROUND px
        surround fall inside one tile pixel and the per-glyph reading has no ink or ground of its own to read; the
        full-size pixels are judged glyph by glyph (measure, solve)."""
        import numpy as np
        if self.empty:
            return None
        return ring_contrast(np.asarray(im.convert("RGB")), self.glyphs, self.origin, None, self.light,
                             ink_fallback=self.fill)

    def record(self) -> Dict[str, Any]:
        """What the still's layout keeps about this element."""
        # cycle 0 round 8: the drawn text itself, so the release gate's figure check (src/figure_gate.py) reads every
        # drawn number from the record
        rec = {"text": self.text, "contrast": self.contrast, "contrast_unaided": self.contrast_unaided, "halo": self.halo,
               "fill": list(self.fill), "font": Path(getattr(self.font, "path", "") or "").name,
               "px": round(float(self.font.size), 1)}
        if getattr(self.font, "_rr_fallback_for", None):   # set in a fallback face: the face it stands in for (QF-94)
            rec["fallback_for"] = self.font._rr_fallback_for
            rec["fallback_px"] = round(float(self.font._rr_px), 1)   # px: the size asked for; this: as drawn
        if getattr(self, "variant", None):   # an overlay label (plan_label): bone / ink / plate, and its plate's box
            rec["variant"] = self.variant
            if getattr(self, "step", None):   # its step on the rule's ladder (label_ladder): one per set (round 8 R1)
                rec["step"] = list(self.step)
            if getattr(self, "backing", None) is not None:
                rec["plate"] = self.backing.record()
        return rec


def plan_text(im: Image.Image, xy, text: str, font, fill, anchor: str = "la", track: float = 0, stroke: int = 0,
              stroke_fill=None, target: Optional[float] = None, halo_px: Optional[int] = None, min_halo: float = 0.0,
              shadow: bool = False, max_halo: float = 0.95, halo_pad: Optional[int] = None,
              features=None) -> TextPlate:
    """A TextPlate for `text` at `xy` on `im`, its halo solved for `target` (brand.PLACE_TARGET by default).
    `halo_px`: the halo's spread (default: a third of the font size, 21-31 px: under 21 the halo does not reach the
    outer edge of the 10 px ring it is measured on, and a thin face on a bright photo stayed under 3:1).
    `halo_pad`: opt-in crop pad for the whole halo (full_halo_pad; TextPlate). A role's font is checked in its colour
    (font_engine.check_colour, round 3 F5)."""
    from .font_engine import check_colour
    check_colour(font, fill)
    from .brand import INK, PLACE_TARGET
    text = drawable(text, font)
    font = field_face(text, font)      # the plate records the face it is drawn in (QF-94)
    halo_px = halo_px if halo_px is not None else int(min(31, max(21, font.size // 3)))
    plate = TextPlate(text, font, fill, xy, anchor, track, stroke, stroke_fill if stroke_fill is not None else INK,
                      halo_px, shadow, im.size, halo_pad=halo_pad, features=features)
    return plate.solve(im, PLACE_TARGET if target is None else target, min_halo, max_halo)


def place_text(im: Image.Image, xy, text: str, font, fill, anchor: str = "la", track: float = 0, stroke: int = 0,
               stroke_fill=None, target: Optional[float] = None, halo_px: Optional[int] = None, min_halo: float = 0.0,
               shadow: bool = False, layout=None, name: str = "", zone=None, record: bool = True,
               features=None):
    """Draws one text element at a measured contrast (see above): returns (image, plate). With `layout` (a
    still_layout.Layout) the element's box is recorded under `name` with its measured ratio, so the still's
    record says how legible each line is, not only where it is."""
    plate = plan_text(im, xy, text, font, fill, anchor, track, stroke, stroke_fill, target, halo_px, min_halo, shadow,
                       features=features)
    out = plate.draw(im)
    if layout is not None and record and not plate.empty:
        layout.add(name, plate.box, zone)
        layout.elements[-1].update(plate.record())
    return out, plate


# ---- overlay labels on bright grounds (operator ruling 2, 2026-11-17; official panel 1 consensus 7): a label set over
# a picture (the loop bridge's FOLLOW, the end card's follow line, the end screen's WATCH NEXT and every kicker, a
# map's or route's place labels, a then-and-now marker) is planned by plan_label ONLY, in this order:
#   1. its own colour(s) (gold, else bone) on a halo of one spread never deeper than tok("halo.label_max") (0.16);
#   2. the light-ground variant: INK type, no halo ("dark type first where it fits"), judged on the darkest ground
#      it sits on;
#   3. a HELD INK PLATE behind the label (LabelBacking: INK at tok("plate.held"), round each row's ink padded by
#      tok("plate.label_pad") em of the first row's size, corners tok("plate.radius") at 1080 wide), its colour on it.
# The halo exception (a halo past the cap: 0.24-1.0 clouds) is retired for these labels; a label none of the three
# carries is not drawn and the record says why. The masthead keeps its own ruled exception (ruling 4, 2026-11-16).
LABEL_VARIANTS = ("colour", "bone", "ink", "plate")


class LabelBacking:
    """The held INK plate behind one row of an overlay label: a rounded rectangle on `box` (canvas px, kept to the
    canvas `size`), INK at `alpha`, corner `radius` on the `corners` (tl, tr, br, bl) it rounds, drawn antialiased
    (4x). A label of several rows lays one plate per row, each hugging its row's ink, the rows' plates meeting half
    way between the rows with square inner corners (plan_label): one stepped plate, no seam, no doubled alpha, and no
    plate reaching past its own row's words over a neighbour's (a route's country name read 1.04:1 under a two-row
    stop name's single plate). A map name (plan_label one_plate, maps16 round 6b-2) gives every row the rows' whole
    width instead: one rounded shape inside the label's own placed box, which other words already keep clear of."""

    SS = 4

    def __init__(self, box, size, alpha: float, radius: float, corners=(True, True, True, True)):
        x0, y0 = max(0, round(box[0])), max(0, round(box[1]))
        x1, y1 = min(int(size[0]), round(box[2])), min(int(size[1]), round(box[3]))
        self.box, self.alpha, self.radius = (x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)), float(alpha), float(radius)
        self.joined = not (corners[0] or corners[1])      # another row's plate stands on it (a square top edge)
        w, h = self.box[2] - x0, self.box[3] - y0
        r = max(0.0, min(self.radius, w / 2, h / 2))
        big = Image.new("L", (w * self.SS, h * self.SS), 0)
        ImageDraw.Draw(big).rounded_rectangle([0, 0, w * self.SS - 1, h * self.SS - 1], round(r * self.SS), fill=255,
                                              corners=tuple(bool(c) for c in corners))
        self.mask = big.resize((w, h), Image.BOX)
        self.devices: list[tuple[tuple[int, int, int, int], tuple[int, int, int]]] = []   # (box, colour) drawn ON it

    def band(self, y0: float, y1: float) -> "_BackingBand":
        """The plate's rows from canvas y `y0` to `y1` (clamped to its box)."""
        return _BackingBand(self, max(self.box[1], round(y0)), min(self.box[3], round(y1)))

    def draw(self, im: Image.Image, alpha: float = 1.0, dy: float = 0) -> Image.Image:
        """The whole plate on `im` (planning: the ground the label's rows are judged on)."""
        return self.band(self.box[1], self.box[3]).draw(im, alpha, dy)

    def record(self) -> dict[str, Any]:
        return {"box": list(self.box), "alpha": round(self.alpha, 4), "radius": round(self.radius, 1)}


class _BackingBand:
    def __init__(self, parent: LabelBacking, y0: int, y1: int):
        self.parent, self.y0, self.y1 = parent, y0, max(y0, y1)

    def draw_moved(self, im: Image.Image, alpha: float, move: "Move") -> Image.Image:
        """The band under a fractional move, on `im` itself. The first pixel row it shares with the plate standing on
        it takes only what that plate left uncovered, so no lighter line shows where two rows' plates meet."""
        from . import raster
        from .brand import INK
        from .moving_text import Mask, lay
        if alpha <= 0 or self.y1 <= self.y0:
            return im
        p = self.parent
        a = p.alpha * min(1.0, float(alpha))
        got, at = Mask(p.mask.crop((0, self.y0 - p.box[1], p.mask.width, self.y1 - p.box[1])),
                       (p.box[0], self.y0), soft=True).at(move)
        got = got.copy()
        if p.joined and self.y0 == p.box[1]:
            top = move.point(0, self.y0)[1]
            row, share = int(top // 1) - at[1], 1.0 - top % 1.0        # its own cover of that pixel row
            if 0 <= row < got.shape[0] and share > 0:
                rest = 1.0 - (1.0 - a) / (1.0 - (1.0 - share) * a) if a < 1 else 1.0
                got[row] = (got[row] / share * (rest / a)).clip(0, 255)
        lay(im, INK, got, at, a)
        for (bx0, by0, bx1, by1), colour in p.devices:
            ry0, ry1 = max(by0, self.y0), min(by1, self.y1 - 1)
            if ry1 >= ry0:
                x0, y0, x1, y1 = move.box((bx0, ry0, bx1 + 1, ry1 + 1))
                raster.Draw(im, "RGBA").rectangle([x0, y0, x1 - 1, y1 - 1],
                                                  fill=(*colour[:3], round(255 * min(1.0, float(alpha)))))
        return im

    def draw(self, im: Image.Image, alpha: float = 1.0, dy: float = 0) -> Image.Image:
        if alpha <= 0 or self.y1 <= self.y0:
            return im
        if not whole_px(dy):
            from .moving_text import Move
            return self.draw_moved(im.copy(), alpha, Move(dy=dy))
        from .brand import INK
        p = self.parent
        x0, top = p.box[0], p.box[1]
        mask = p.mask.crop((0, self.y0 - top, p.mask.width, self.y1 - top))
        a = p.alpha * min(1.0, float(alpha))
        layer = Image.new("RGBA", mask.size, tuple(INK) + (255,))
        layer.putalpha(mask.point(lambda v: round(v * a)))
        mode = im.mode
        rgba = im.convert("RGBA")
        y = self.y0 + round(dy)
        if y >= rgba.height or y + mask.height <= 0:
            return im
        region = rgba.crop((x0, y, x0 + mask.width, y + mask.height))
        region = Image.alpha_composite(region, layer)
        if p.devices:   # a device the label draws with it (a kicker's lead rule): on the plate, in its band's rows
            for (bx0, by0, bx1, by1), colour in p.devices:
                ry0, ry1 = max(by0, self.y0), min(by1, self.y1 - 1)
                if ry1 >= ry0:
                    over = Image.new("RGBA", region.size, (0, 0, 0, 0))
                    ImageDraw.Draw(over).rectangle([bx0 - x0, ry0 - self.y0, bx1 - x0, ry1 - self.y0],
                                                   fill=tuple(colour[:3]) + (round(255 * min(1.0, float(alpha))),))
                    region = Image.alpha_composite(region, over)
        rgba.paste(region, (x0, y))
        return rgba if mode == "RGBA" else rgba.convert(mode)

    def record(self) -> dict[str, Any]:
        return self.parent.record()


def label_ladder(colours, ink: bool = True, colour_held: bool = False) -> list[tuple[str, int]]:
    """The overlay-label rule's steps, least intrusive first, as (stage, colour index) pairs: each colour on the
    label halo ("halo", k), then INK type ("ink", -1) unless `ink` is False, then each colour on the held INK plate
    ("plate", k). A step names a treatment exactly (its backing and its fill), so two labels on one step look alike.
    `colour_held` (freeze cycle 4, SYS item 3: the ONE kicker colour rule): the label's own colour is its meaning (a
    kicker's accent), so the ground is answered by the backing before the colour gives way to another colour: its
    first colour on the halo, then INK type where `ink` allows it (the binding ink rule, ruling 2026-11-17: a bright
    or paper ground takes INK type, no halo and no plate, before any held plate), then its first colour on the held
    plate, and only then the other colours (a palette whose colour misses the gate even on the plate; recorded by the
    step drawn). So a kicker never gives way to bone while its colour holds on the plate."""
    n = len(colours)
    if colour_held and n:
        return ([("halo", 0)] + ([("ink", -1)] if ink else []) + [("plate", 0)]
                + [("halo", k) for k in range(1, n)] + [("plate", k) for k in range(1, n)])
    return ([("halo", k) for k in range(n)] + ([("ink", -1)] if ink else []) + [("plate", k) for k in range(n)])


# Freeze cycle 8 (maps16 round 5, lander ruling on round 4: a name and its own pin never overlap, standard
# cartographic practice): px a held plate keeps from a box it never covers (its own marker). The site name's
# placement (graphics.plate_meets_marker) excludes every position closer than this, so the cut always clears.
PLATE_KEEP_OFF_AIR = 4.0


def held_plate_hold(pad: float) -> float:
    """The least a held plate row reaches past its ink on a side cut back to a keep-off box (held_plate_row)."""
    return min(pad, max(2.0, pad / 2))


def held_plate_row(rect, ink, keep_off, pad: float):
    """Freeze cycle 8 (maps16 round 4, review F4: the site's held plate covered its own pin head): a held plate row's
    rectangle kept off each `keep_off` box (grown PLATE_KEEP_OFF_AIR) by construction: the side facing the box is cut
    back to it (of the cuts that clear it, the one that keeps the most plate), never closer to the row's `ink` than
    half its pad. A box no such cut clears leaves the row as it was (the plate the label needs comes first)."""
    x0, y0, x1, y1 = (float(v) for v in rect)
    hold = held_plate_hold(pad)
    for kb in keep_off:
        k0, k1, k2, k3 = (float(kb[0]) - PLATE_KEEP_OFF_AIR, float(kb[1]) - PLATE_KEEP_OFF_AIR,
                          float(kb[2]) + PLATE_KEEP_OFF_AIR, float(kb[3]) + PLATE_KEEP_OFF_AIR)
        if k2 <= x0 or k0 >= x1 or k3 <= y0 or k1 >= y1:
            continue
        cuts = [(x0, y0, min(x1, k0), y1), (max(x0, k2), y0, x1, y1), (x0, y0, x1, min(y1, k1)), (x0, max(y0, k3), x1, y1)]
        # only the side cut is held to the ink (round 5: a lower row's top is the cut between rows, nearer its ink
        # than the hold, and refused every cut, so Aswan 9:16's QUARRIES plate stayed on the pin)
        legal = [c for side, c in enumerate(cuts) if (c[2] >= ink[2] + hold, c[0] <= ink[0] - hold,
                                                      c[3] >= ink[3] + hold, c[1] <= ink[1] - hold)[side]]
        if legal:
            x0, y0, x1, y1 = max(legal, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
    return (x0, y0, x1, y1)


def plan_label(ground: Image.Image, rows, colours, *, target: float, halo_px: int | None = None,
               halo_max: float | None = None, dark_ground: Image.Image | None = None, extra=(),
               ink: bool = True, start: str = "colour", only: tuple | None = None, colour_held: bool = False,
               keep_off=(), one_plate: bool = False,
               ) -> tuple[list[TextPlate], dict[str, Any]]:
    """An overlay label's rows ((xy, text, font, anchor, track) each) planned by the ONE rule above, every row in one
    variant: (plates, record). `colours` are the label's own fills in order (a kicker: gold, then bone); `ground` is
    the brightest picture it sits on (where bone is weakest), `dark_ground` the darkest (where INK type is weakest;
    default `ground`); `extra` boxes the plate must also hold (a kicker's rule); `keep_off` boxes the plate never
    covers (a map label's own marker: held_plate_row). `one_plate`: a several-row label's held plate is one rounded
    shape over every row (each row's band as wide as the widest), not a stepped one (maps16 round 6b-2, review F5;
    a `keep_off` cut still trims its own row). `halo_px` is the halo's one spread
    (default the label halo's, tok("halo.label_spread") em) and `halo_max` its cap, never above tok("halo.label_max").
    A variant holds when every row reaches `target` as planned AND drawn together, on every ground. `ink` False skips
    the light-ground INK variant (a label whose colour carries meaning there, or a ground with line art under it).
    A `colours` entry may be a list, one colour per row (a then-and-now marker: its kicker and its year). `start`
    skips the variants before it (LABEL_VARIANTS order). `only` (a label_ladder step) tries that one step and no
    other: the set planner's (plan_label_set) way to give every member of a set one treatment. `colour_held`: the
    label's first colour holds before any other (label_ladder; a kicker). The record names the
    step drawn ("step": [stage, k]). No variant: ([], record with shown False and the reason; the caller draws
    nothing)."""
    from .brand import BONE, INK
    from .brand_system import label_halo, tok
    rows = [(xy, drawable(text, font), font, anchor, track) for xy, text, font, anchor, track in rows]
    size_px = float(rows[0][2].size)    # the plate's padding is the first row's (a marker's kicker over its year)
    _, cap = label_halo(size_px)
    spreads = [int(label_halo(r[2].size)[0] if halo_px is None else halo_px) for r in rows]   # each row its own
    cap = min(cap, float(tok("halo.label_max")) if halo_max is None else min(float(halo_max), cap))
    dark = dark_ground if dark_ground is not None else ground
    tried: list[tuple[str, float | None]] = []

    def drawn(plates: list[TextPlate], im: Image.Image) -> Image.Image:
        for p in plates:
            im = p.draw(im)
        return im

    def holds(plates: list[TextPlate], grounds) -> bool:
        if not plates or all(p.empty for p in plates):
            return False
        worst = min((p.contrast if p.contrast is not None else 0.0) for p in plates if not p.empty)
        for g in grounds:
            out = drawn(plates, g)
            worst = min([worst] + [(p.measure(out) or 0.0) for p in plates if not p.empty])
        tried.append((variant, round(worst, 3)))
        return worst >= target - 1e-9

    def done(plates: list[TextPlate], name: str, step: tuple[str, int]):
        for p in plates:
            p.variant, p.halo_exception, p.step = name, False, (str(step[0]), int(step[1]))
        vals = [p.contrast for p in plates if not p.empty and p.contrast is not None]
        return plates, {"shown": True, "variant": name, "step": list(step), "contrast": min(vals) if vals else None,
                        "halo": max((p.halo for p in plates), default=0.0), "target": target,
                        "plate": plates[0].backing.record() if getattr(plates[0], "backing", None) else None}

    def per_row(colour) -> list:
        return [tuple(c[:3]) for c in colour] if isinstance(colour, list) else [tuple(colour[:3])] * len(rows)

    def halo_variant(k: int) -> str:
        fills = per_row(colours[k])
        return "bone" if all(f == tuple(BONE) for f in fills) else ("colour" if k == 0 else "bone")

    order_of = {v: i for i, v in enumerate(LABEL_VARIANTS)}
    skip_before = order_of.get(start, 0)
    many = [ground] if dark is ground else [ground, dark]
    steps = label_ladder(colours, ink, colour_held)
    if only is not None:
        steps = [s for s in steps if s == (str(only[0]), int(only[1]))]
    else:   # `start` skips the variants before it (a halo step by its variant's name, INK and the plate by theirs)
        steps = [s for s in steps if order_of[halo_variant(s[1]) if s[0] == "halo" else s[0]] >= skip_before]
    variant = ""
    backed = bands = None

    def held_plate():
        """The held plate: its box from the rows' ink (a bare TextPlate measures the ink) and the extra devices;
        (the ground with the plate on it, its band per row), or None when the label has no ink."""
        bare = [TextPlate(text, font, INK, xy, anchor, track, 0, INK, 0, False, ground.size)
                for xy, text, font, anchor, track in rows]
        boxes = [p.box for p in bare if not p.empty] + [tuple(b) for b in extra]
        if not boxes:
            return None
        from .brand_system import scaled
        pad = tok("plate.label_pad") * size_px
        order = sorted(range(len(rows)), key=lambda i: bare[i].box[1])
        cuts = ([min(b[1] for b in boxes) - pad] + [round((bare[order[j]].box[3] + bare[order[j + 1]].box[1]) / 2)
                                                    for j in range(len(order) - 1)] + [max(b[3] for b in boxes) + pad])
        out_bands = {}
        out = ground
        spans = []
        for j, i in enumerate(order):   # one plate per row, hugging its ink (and the devices in its rows)
            own = [bare[i].box] + [tuple(b) for b in extra if cuts[j] <= (b[1] + b[3]) / 2 <= cuts[j + 1]]
            spans.append((min(b[0] for b in own) - pad, max(b[2] for b in own) + pad))
        if one_plate:   # every row's band the rows' whole width: one rounded shape, its outline unstepped
            spans = [(min(s[0] for s in spans), max(s[1] for s in spans))] * len(spans)
        for j, i in enumerate(order):
            top_row, bottom_row = j == 0, j == len(order) - 1
            rect = held_plate_row((spans[j][0], cuts[j], spans[j][1], cuts[j + 1]), bare[i].box, keep_off, pad)
            row = LabelBacking(rect,
                               ground.size, float(tok("plate.held")), scaled(tok("plate.radius"), ground.size[0]),
                               corners=(top_row, top_row, bottom_row, bottom_row))
            out_bands[i] = row.band(row.box[1], row.box[3])
            out = row.draw(out)
        return out, out_bands

    for stage, k in steps:
        if stage == "halo":
            variant = halo_variant(k)
            plates = [plan_text(ground, xy, text, font, f, anchor, track, target=target, halo_px=sp, max_halo=cap,
                                halo_pad=full_halo_pad(sp))
                      for (xy, text, font, anchor, track), f, sp in zip(rows, per_row(colours[k]), spreads)]
            if holds(plates, many):
                return done(plates, variant, (stage, k))
        elif stage == "ink":
            variant = "ink"
            plates = [plan_text(dark, xy, text, font, INK, anchor, track, target=target, halo_px=0)
                      for xy, text, font, anchor, track in rows]
            if holds(plates, [dark] if dark is ground else [dark, ground]):
                return done(plates, variant, (stage, k))
        else:
            if backed is None:
                held = held_plate()
                if held is None:
                    continue
                backed, bands = held
            variant = "plate"
            plates = []
            for i, ((xy, text, font, anchor, track), f) in enumerate(zip(rows, per_row(colours[k]))):
                p = plan_text(backed, xy, text, font, f, anchor, track, target=target, halo_px=0)
                p.backing = bands[i]   # holds() then reads it drawn, plate and all, on every ground
                plates.append(p)
            if holds(plates, many):
                return done(plates, variant, (stage, k))
    best = max((c for _, c in tried if c is not None), default=None)
    return [], {"shown": False, "target": target, "tried": tried, "best_tried": best,
                "reason": f"under {target}:1 in every overlay-label variant (best {best})"
                          + (f" (step {list(only)} only)" if only is not None else "")}


def step_key(step) -> tuple[str, int] | None:
    """A recorded step ([stage, k] or (stage, k)) as a comparable tuple; None for none."""
    return (str(step[0]), int(step[1])) if step else None


def set_step(ladder, passes) -> tuple[str, int] | None:
    """The ONE step for a set of labels (operator ruling 2 applied per set, cycle 0 round 8 R1): the least intrusive
    step of `ladder` that every member's `passes` (the steps its own ground holds) contains; None when no one step
    holds for all (the members then keep their own steps: a gate is never traded for consistency)."""
    sets = [{step_key(s) for s in p} for p in passes]
    for s in ladder:
        if all(step_key(s) in p for p in sets):
            return step_key(s)
    return None


def label_passes(ground: Image.Image, rows, colours, *, ink: bool = True, colour_held: bool = False,
                 **kw) -> list[tuple[str, int]]:
    """Every label_ladder step that holds `rows` at the gate on `ground` (plan_label's own test, step by step)."""
    return [s for s in label_ladder(colours, ink, colour_held)
            if plan_label(ground, rows, colours, ink=ink, only=s, colour_held=colour_held, **kw)[1]["shown"]]


def plan_label_set(members: list[dict[str, Any]]) -> tuple[list[tuple[list[TextPlate], dict[str, Any]]], dict[str, Any]]:
    """The overlay labels of ONE set (a then-and-now pair, an end screen's labels, ...) planned on one treatment: each
    member a dict of plan_label's arguments (ground, rows, colours, target, and its own dark_ground / extra / ink).
    Each member first takes its own step; a member no step carries is not drawn and does not hold the others back.
    When the drawn members' steps differ, the set takes the least intrusive step that holds on EVERY drawn member's
    ground (set_step; their ladders' common steps only: a member that may not take INK type keeps the set off it),
    and every member is planned on it. When none holds for all, each keeps its own (the gates are never traded) and
    the record says so. Returns ([(plates, record)] per member, the set's record)."""
    own = [plan_label(**m) for m in members]
    shown = [i for i, (_, r) in enumerate(own) if r["shown"]]
    steps = {step_key(own[i][1]["step"]) for i in shown}
    if len(steps) <= 1:
        rec = {"members": len(members), "drawn": len(shown), "uniform": True,
               "step": list(next(iter(steps))) if steps else None}
        return own, rec
    ladders = [label_ladder(members[i]["colours"], members[i].get("ink", True), members[i].get("colour_held", False))
               for i in shown]
    common = [s for s in ladders[0] if all(s in L for L in ladders[1:])]
    lowest = max(common.index(s) if s in common else 0 for s in steps)   # no member holds a step below its own
    for s in common[lowest:]:
        trial = {i: plan_label(**members[i], only=s) for i in shown}
        if all(r["shown"] for _, r in trial.values()):
            out = [trial.get(i, own[i]) for i in range(len(members))]
            return out, {"members": len(members), "drawn": len(shown), "uniform": True, "step": list(s),
                         "own_steps": [own[i][1].get("step") for i in shown]}
    return own, {"members": len(members), "drawn": len(shown), "uniform": False, "step": None,
                 "own_steps": [own[i][1].get("step") for i in shown],
                 "reason": "no one overlay-label step holds the gate on every member's ground"}


def record_contrast(layout, name: str, plates: List[TextPlate], zone=None):
    """Several placed lines recorded as one block (still_layout.Layout.block) with the lowest ratio among them."""
    plates = [p for p in plates if not p.empty]
    if layout is None or not plates:
        return None
    from .still_layout import union
    box = layout.add(name, union([p.box for p in plates]), zone)
    worst = min(plates, key=lambda p: p.contrast if p.contrast is not None else 99.0)
    layout.elements[-1].update(worst.record())
    layout.elements[-1]["text"] = drawn_text(plates)   # every line of the block, not the worst one's alone
    return box


def _reading_lines(ps) -> list[list]:
    """`ps` grouped into lines, top to bottom: the same line when the boxes overlap over half the shorter one's
    height."""
    lines: list[list] = []
    for p in sorted(ps, key=lambda p: p.box[1]):
        y0, y1 = p.box[1], p.box[3]
        if lines:
            ly0, ly1 = min(q.box[1] for q in lines[-1]), max(q.box[3] for q in lines[-1])
            if min(y1, ly1) - max(y0, ly0) > 0.5 * min(y1 - y0, ly1 - ly0):
                lines[-1].append(p)
                continue
        lines.append([p])
    return lines


def _line_order(line) -> list:
    """One line's plates in reading order: left to right by column, and a column of runs stacked beside a taller
    one read top to bottom (freeze cycle 3, stress realism item 2: the carousel stat slide's "MILLION" over "YEARS
    AGO" beside "94–104" was read '94–104 YEARS MILLION AGO', and the release gate failed a figure drawn whole). A
    column: plates whose x ranges overlap, chained."""
    cols: list[list] = []
    for p in sorted(line, key=lambda q: q.box[0]):
        if cols and p.box[0] < max(q.box[2] for q in cols[-1]):
            cols[-1].append(p)
        else:
            cols.append([p])
    out = []
    for col in cols:
        if len(col) == 1:
            out += col
            continue
        for sub in _reading_lines(col):
            out += sorted(sub, key=lambda q: q.box[0])
    return out


def drawn_text(plates) -> str:
    """The words several plates draw, in reading order (by baseline, then x; a stacked column top to bottom), runs on
    one line and the lines joined by spaces, so a hedge on one run ("UP TO") and its figure on the next read as one
    figure."""
    ps = [p for p in plates if not getattr(p, "empty", False) and getattr(p, "text", "")]
    if not ps:
        return ""
    return " ".join(" ".join(str(p.text).split()) for line in _reading_lines(ps) for p in _line_order(line))


def remeasure(layout, im: Image.Image, plates: Dict[str, List[TextPlate]]) -> None:
    """The delivered ratios (after JPEG, say) written over the planned ones in `layout`'s elements, by name."""
    for e in getattr(layout, "elements", []):
        ps = [p for p in plates.get(e["name"], []) if not p.empty]
        vals = [v for v in (p.measure(im) for p in ps) if v is not None]
        if vals:
            e["contrast_planned"] = e.get("contrast")
            e["contrast"] = min(vals)


def spoken_system(narration: str, dimension: str = "length") -> Optional[str]:
    """The unit system ("metric" or "imperial") the narration speaks first for a dimension, None if it gives
    none: a figure drawn without a figure to copy is drawn in this system."""
    for m in _FIGURE.finditer(narration or ""):
        info = _unit(m.group("unit"))
        if info and _figure_ok(m) and info[0] == dimension:
            return info[1]
    return None
