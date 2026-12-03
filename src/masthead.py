"""
src/masthead.py
===============
The masthead, one treatment for every surface that carries it (design-freeze cycle 0, src/brand_system.py): the gold
diamond with its INK edge, then the brand name in the masthead face at weight 700, tracked, in BONE.

Its ground is solved in the order the operator ruled (round 3 (2)): nothing where bone already reaches the target;
else a soft INK gradient from the top edge (full width, never bounded in x, easing out by smoothstep), as light as
the target needs and never past `scrim.masthead_peak` (0.60) at its peak; else that 0.60 gradient plus the name's
own halo up to `halo.masthead_max` (0.16); else, under the same shape, the ground's highlights levelled down (the
park's step 5: no hue changed, never under `scrim.levels_floor`); else the light-ground variant (the name in INK) where
that reads better. Round 7 (preview panel F7: the INK variant was never chosen, even on near-white): the light variant
sits on its own least LIFT, a bone gradient from the top edge in the dark scrim's shape and under its cap
(scrim.masthead_peak), recorded as `light_lift`; it is taken where bone under the full dark scrim and its halo stays
short of the target and the light variant reaches it (only a light ground lets INK reach the target), and again
before the exception wherever bone misses the gate; else (operator ruling 4, 2026-11-16) the HALO EXCEPTION: the least halo
above HALO_CAP (0.16), up to HALO_EXCEPTION_CAP (0.24), that brings the bone name to the gate, recorded as
`halo_exception` (brand_system's gate pair; no brand moves either).

One gate (cycle 0 round 6): every masthead on every surface passes `verify` (its room, its name at the gate, its mark
at contrast.mark on the pixels it changes) before anything of it is drawn, and the mark is drawn only by `draw_mark`;
`draw` here, the end card and end screen, and the cover and hook paths all call them.

Contrast is judged GLYPH BY GLYPH (cycle 0 rounds 2-3, adversary findings 2 and r2-1): the element's ring contrast on
the composed pixels and, for every glyph (a connected component of the ink), the ground under its own ink pixels plus
its immediate surround, at the 95th percentile (`glyph_contrast`, `judge`): no more than 5 % of any glyph may sit on
ground that fails the ratio, whatever a feature's width, offset or angle. Fail closed (finding 1): where no ruled step brings the worst local
contrast to the gate (`contrast.masthead_gate`, 5.5), the masthead is NOT drawn: `draw` returns the image untouched
and the record says `shown: False` with the reason and the best ratio reached (the caller keeps the record where the
lander reads it).

The mark (finding 3): the gold fill is drawn first and the INK edge over it, so the edge survives on any ground (a
gold band included); its non-text contrast (the better of the edge and the fill against the ground around it, WCAG
1.4.11) is recorded against `contrast.mark`.
"""
from __future__ import annotations

import logging
from typing import Any

from PIL import Image, ImageDraw

from . import brand
from .brand_system import HALO_EXCEPTION_CAP, colour_of, masthead_spec, tok
from .typography import (
    GLYPH_MIN_PX,
    GLYPH_PCT,  # noqa: F401  (the per-glyph method's constants, kept importable here)
    GLYPH_SURROUND,  # noqa: F401
    RING_PCT,
    _lin,
    _tail,
    cap_height,
    get_font,
    plan_text,
    rel_luminance,
    tracked_width,
)
from .typography import glyph_contrast as typography_glyph_contrast

log = logging.getLogger(__name__)

SCRIM_STEPS = 8     # bisection steps for the least scrim peak
LEVELS_STEP = 5     # the levels ceiling is searched in steps of this (255 down to scrim.levels_floor)


def font_for(size: float, role: str = "masthead"):
    """The masthead's face at `size`. `role`: its type role, "masthead", or a declared exception the caller names
    (brand_system.DECLARED_SIZES: the YouTube thumbnail's "masthead.youtube" step, captype c8 round 8)."""
    return get_font(brand.MASTHEAD_FONT, size, weight=tok("masthead.weight"), role=role)


FIT_STEP = 2.0   # px: the masthead's fit ladder steps down by this from its canvas size to its floor


def fit_ladder(size: float) -> list[float]:
    """The masthead's declared fit ladder on a canvas whose masthead size is `size`: `size`, then FIT_STEP px steps
    down to tok("masthead.fit_floor") x `size` (a token with a declared range, read now), the exact floor its last step
    (round 6: the 2 px steps from 53 1/3 px stopped at 41 1/3 and refused a name that fits at the 40 px floor)."""
    floor = tok("masthead.fit_floor") * size
    steps, s = [], float(size)
    while s >= floor - 1e-9:
        steps.append(s)
        s -= FIT_STEP
    if steps[-1] > floor + 1e-9:
        steps.append(floor)
    return steps


def fit_size(size: float, room: float, x0: float = 0.0) -> float | None:
    """The largest size on the fit ladder whose group fits `room`; None below the floor (the masthead is refused).
    `x0`: the diamond's left point (its fraction places the name's pixels; group_width)."""
    return next((s for s in fit_ladder(size) if group_width(s, x0) <= room + 1e-9), None)


def group_width(size: float, x0: float = 0.0, text: str | None = None) -> float:
    """The masthead's DRAWN width at `size`: from the diamond's left point `x0` to the right edge of the last pixel the
    group draws (measure sweep r7 #6: the tracked advance omitted the last glyph's overhang, and "AVAVAV" drew 1.8 px
    past the room it was accepted in). The name is rasterised as the plate draws it (font_engine.draw_run, tracked,
    at `x0`'s fraction), so its overhang, combining marks and antialiased edge are counted; the diamond spans 2 x
    mark_r. Unrounded; the left edge is x0 unless an ink overhang reaches further left. `text`: another line of the
    name set in the group's place (freeze cycle 6: a line of the stacked form; default the whole name)."""
    import math

    from .font_engine import draw_run
    spec = masthead_spec(size)
    font = font_for(size)
    lead = 2 * spec["mark_r"] + spec["gap"]
    frac = float(x0) - math.floor(float(x0))
    margin = math.ceil(2 * size) + 8
    text = brand.MASTHEAD if text is None else text
    adv = tracked_width(text, font, spec["track"])
    W, H = math.ceil(frac + lead + max(0.0, adv) + 2 * margin), math.ceil(4 * size) + 16
    m = Image.new("L", (W, H), 0)
    draw_run(ImageDraw.Draw(m), (margin + frac + lead, 2 * size + 8), text, font, 255, "ls", spec["track"])
    bb = m.getbbox()
    left, right = margin + frac, margin + frac + 2 * spec["mark_r"]
    if bb is not None:
        left, right = min(left, float(bb[0])), max(right, float(bb[2]))
    return right - left


# ------------------------------------------------------------------------------------------------ the hook ratio
# Freeze cycle 6 (stream MASTHEAD M1, panel 7 PL3; lander rulings 2026-11-27, round 2 of the stream): the mark never
# competes with the hook. ONE rule for every hook surface that carries a masthead (the Instagram and Facebook carousel
# covers, the YouTube thumbnail; the Reel cover and its grid tile carry none, operator ruling 2), measured on the
# surface's OWN drawn first title row, with ONE token (masthead.hook_ratio_max): the masthead's drawn group width
# (the diamond's left point to the name's last ink) over the ink width of the first title row as drawn.
# The remedy is a second LOCKUP FORM of the masthead, never a smaller size (round 1 stepped the size down its ladder:
# 20 covers and 4 thumbnails stayed over, one post showed the mark at two sizes, a smaller mark read lower after the
# re-encode; withdrawn by the lander): STACKED, the name on two lines at the same size, tracking and weight as the
# one-line form, the second line one stack pitch (cap x (1 + masthead.stack_gap)) under the first, both lines from the
# same left edge, the diamond centred on the stack's cap block. The break comes from the name by rule (stack_lines):
# between words, the break that makes the two lines most even; a one-word name has no stacked form. A hook surface
# takes the stacked form where the one-line form's ratio over its own first row exceeds the token; the stacked ratio
# is then recorded, and where even it exceeds the token it is drawn stacked and recorded at its ceiling.
# ONE form per post: a deck whose cover (Instagram or Facebook copy) takes the stacked form draws it on every slide of
# both copies (multi_format: the deck's masthead_form); a YouTube thumbnail decides for itself.
HOOK_SURFACES = ("carousel cover", "Facebook carousel cover", "YouTube thumbnail")
FORMS = ("line", "stacked")
# Freeze cycle 8 (captype item 3; panel 9 TY-B1/D2, TY-R2-MASTFORM, BC-01, BC-B1: the wordmark drew stacked on the
# dark Wieliczka thumbnail and carousel covers and on one line on every other copy of the same surface, so a channel
# grid showed the mark in two shapes). ONE wordmark form per surface type, by rule, never by ground: the table below.
# Every type takes the one-line form, the brand's mark on every other surface (end card, end screen, decks' interiors):
# by the trade-off order one system across surfaces comes before hierarchy, and the stacked form for every hook surface
# would have changed every cover and every slide of every deck (one form per post) to fix the minority that stacked. A
# hook surface whose one-line group is over masthead.hook_ratio_max of its first title row is recorded at its ceiling
# (hook_record, WORDMARK_FORM_RULE). The stacked form stays in the system (a brand may rule a type stacked here).
WORDMARK_FORM_BY_TYPE = True   # False: the cycle-6 per-post chooser (title row and ground), kept as the alternative
WORDMARK_FORMS = {"carousel cover": "line", "Facebook carousel cover": "line", "YouTube thumbnail": "line"}
WORDMARK_FORM_RULE = ("one wordmark form per surface type (freeze cycle 8, captype item 3): masthead.WORDMARK_FORMS, "
                      "never chosen by the ground; on a carousel cover the stacked form where the one-line form breaks "
                      "its size token (masthead.hook_ratio_max of the first title row; lander ruling F7, round 3)")
# Lander ruling F7 (round 3, 2026-12-01): a token breached by rule is not a ceiling. The carousel covers (whose form the
# whole post takes, multi_format._deck_masthead_form) draw the stacked form where the one-line group is over
# masthead.hook_ratio_max of the first title row (the 3 Nazca covers: 1.39 against 0.78); recorded on hook_record. The
# YouTube thumbnail keeps its one-line mark (ruling C3: judged as a mark beside YouTube's own channel name).
STACK_WHERE_LINE_BREAKS = ("carousel cover", "Facebook carousel cover")


def surface_form(surface: str) -> str:
    """The wordmark form a surface type draws (WORDMARK_FORMS; "line" for a type it does not name, and for a brand
    name with no stacked form)."""
    form = WORDMARK_FORMS.get(surface, "line")
    return form if form == "line" or stack_lines() is not None else "line"


def ink_row(plates) -> float | None:
    """The ink width of the FIRST drawn row of `plates` (TextPlates of one text element, e.g. a heading's runs): the
    plates on the highest baseline, from the leftmost to the rightmost raster ink (plate.box). None when nothing of
    them is drawn."""
    drawn = [p for p in plates if not getattr(p, "empty", False)]
    if not drawn:
        return None
    top = min(p.xy[1] for p in drawn)
    row = [p for p in drawn if abs(p.xy[1] - top) < 1]
    return float(max(p.box[2] for p in row) - min(p.box[0] for p in row))


def stack_lines(name: str | None = None, size: float = 64.0) -> tuple[str, str] | None:
    """The stacked form's two lines of the brand name (brand.MASTHEAD by default): the break between words that makes
    the two lines' drawn widths most even (a tie: the longer first line); None for a one-word name (no stacked form)."""
    words = str(brand.MASTHEAD if name is None else name).split()
    if len(words) < 2:
        return None
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        wa, wb = (group_width(size, text=t) for t in (a, b))
        key = (abs(wa - wb), -wa)
        if best is None or key < best[0]:
            best = (key, (a, b))
    return best[1]


# Lander ruling (2026-11-27, round 2 review): the stacked form stays inside the scrim region the one-line form already
# has (no new reach, no new darkening). STACK_SHIFT: how many stack pitches the FIRST line's baseline sits above the
# one-line form's baseline: 1.0 puts the stack's last baseline on the one-line baseline (the first line above it,
# higher on the same ramp); 0.5 centres the stack on the one-line cap block; 0.0 hangs it from the one-line cap line.
# Measured on the 13 dev posts that take the stacked form (hand-back "Review fixes", 2026-11-27): 1.0 and 0.5 both
# leave 0 of 166 slides failing against base (every one of those posts falls back to one line, recorded), and 1.0 puts
# the first line's cap at y 37 on the 1440 slide, over the carousel's safe zone (y 40): 0.5 keeps the stack inside it.
STACK_SHIFT = 0.5


def stack_offset(size: float, shift: float | None = None) -> float:
    """The first line's baseline offset from the one-line baseline (negative: above it); `shift` overrides
    STACK_SHIFT for one draw (0.0: the first line's cap on the one-line form's header line)."""
    return -(STACK_SHIFT if shift is None else shift) * stack_pitch(size)


def stack_pitch(size: float) -> float:
    """Baseline to baseline of the stacked form: the name's cap height x (1 + masthead.stack_gap), the clear field
    between its two lines of capitals."""
    return cap_height(font_for(size)) * (1 + tok("masthead.stack_gap"))


def form_width(size: float, form: str = "line", x0: float = 0.0) -> float:
    """The masthead group's drawn width in `form`: group_width for one line; for the stacked form the diamond and its
    gap, then the wider line's ink."""
    lines = stack_lines(size=size) if form == "stacked" else None
    if lines is None:
        return group_width(size, x0)
    return max(group_width(size, x0, text=t) for t in lines)


def hook_ratio(group: float | None, row: float | None) -> float | None:
    """The mark's drawn group width over the first title row's ink width (None when either is missing)."""
    if not group or not row:
        return None
    return float(group) / float(row)


def hook_holds(group: float | None, row: float | None) -> bool:
    """The ratio is at most the token (no masthead or no title row: nothing competes, it holds)."""
    r = hook_ratio(group, row)
    return r is None or r <= tok("masthead.hook_ratio_max") + 1e-9


def hook_form(size: float, row: float | None, x0: float = 0.0, surface: str = "carousel cover") -> str:
    """The form a hook surface takes: its surface type's one form (surface_form, freeze cycle 8: WORDMARK_FORMS).
    Until cycle 8 it was chosen per post from the title row (stacked where the one-line group was over the ratio),
    which drew one surface type in two forms. WORDMARK_FORM_BY_TYPE False: that cycle-6 chooser (the measured
    alternative, and the cycle-6 pins' builder). Round 3 (ruling F7): a carousel cover whose one-line form breaks its
    size token takes the stacked form (STACK_WHERE_LINE_BREAKS), recorded by hook_record."""
    if not WORDMARK_FORM_BY_TYPE or (surface in STACK_WHERE_LINE_BREAKS and surface_form(surface) == "line"):
        if row is None or stack_lines(size=size) is None or hook_holds(form_width(size, "line", x0), row):
            return "line"
        return "stacked"
    return surface_form(surface)


def hook_record(surface: str, form: str, group: float | None, row: float | None, size_px: float | None,
                line_group: float | None = None, note: str | None = None) -> dict[str, Any]:
    """The hook ratio as the surface drew it: the form, its measures and the token; the one-line form's ratio where
    the stacked form was taken; `at_ceiling` (with what was checked) when the drawn form is still over the token."""
    r = hook_ratio(group, row)
    rec: dict[str, Any] = {"surface": surface, "form": form, "token": "masthead.hook_ratio_max",
                           "max": tok("masthead.hook_ratio_max"),
                           "masthead_px": None if group is None else round(float(group), 1),
                           "first_row_px": None if row is None else round(float(row), 1),
                           "ratio": None if r is None else round(r, 3), "holds": hook_holds(group, row),
                           "size_px": None if size_px is None else round(float(size_px), 2)}
    if line_group is not None and row:
        rec["line_ratio"] = round(float(line_group) / float(row), 3)
    if note:
        rec["note"] = note
    if not rec["holds"]:
        if form == "stacked":
            why = "the stacked form, the masthead's narrowest form, is drawn"
        elif stack_lines() is None:
            why = "the brand name is one word: it has no stacked form"
        elif WORDMARK_FORM_BY_TYPE and surface_form(surface) == "line":
            why = note or ("this surface type draws the one-line form: " + WORDMARK_FORM_RULE)
        else:
            why = note or "the stacked form was not drawn"
        rec["at_ceiling"] = True
        rec["reason"] = f"drawn {form}: its group is {r:.2f} of the first title row (token {rec['max']}); {why}"
    return rec


def platform_contrast(drawn) -> float | None:
    """The drawn masthead's name (masthead.draw's (image, plate, record, box)) measured again after a platform-like
    re-encode of the image (multi_format.platform_encode): what the delivered still's `contrast_platform` reads."""
    im, plate, rec, _ = drawn
    if plate is None or not rec.get("shown"):
        return None
    from .multi_format import platform_encode
    v = plate.measure(platform_encode(im.convert("RGB")))
    return None if v is None else round(float(v), 2)


STACK_NOISE = 0.05   # the re-encode reading's noise: the stacked mark may read this much under the one-line mark


DARKER_LUMA = 2.0   # luma: a pixel this much darker than with the one-line mark counts as darkened (rounding noise)
MARK_PAD = 8        # px around either mark's box that is the mark's own (its ink and halo), not the photograph


def darker_than(im, base, boxes) -> dict[str, float]:
    """Where `im` is darker than `base` outside the marks' `boxes` (each grown by MARK_PAD): the count of pixels more
    than DARKER_LUMA darker, their share of the frame and the largest drop (luma)."""
    import numpy as np
    w = np.array([0.2126, 0.7152, 0.0722], np.float32)
    a = np.asarray(im.convert("RGB"), np.float32) @ w
    b = np.asarray(base.convert("RGB"), np.float32) @ w
    keep = np.ones(a.shape, bool)
    for bx in boxes:
        if bx:
            x0, y0, x1, y1 = (int(v) for v in bx)
            keep[max(0, y0 - MARK_PAD):y1 + MARK_PAD, max(0, x0 - MARK_PAD):x1 + MARK_PAD] = False
    drop = np.where(keep, b - a, 0.0)
    n = int((drop > DARKER_LUMA).sum())
    return {"px": n, "share_pct": round(100.0 * n / drop.size, 4), "max_luma": round(float(drop.max()), 1)}


def stack_check(stacked, line) -> dict[str, Any]:
    """The lander's gates for the stacked form on one slide (rulings 2026-11-27), against the one-line form drawn on
    the same ground: (1) the PHOTOGRAPH is nowhere darker than with the one-line mark (measured on the pixels outside
    both marks, darker_than; a lighter variant, a lift where the one-line mark took the scrim, darkens less and passes);
    (2) the mark's ratio after the platform re-encode not lower than the one-line mark's by more than STACK_NOISE;
    with the 5.5:1 gate (the stacked mark drawn). {"ok", "why" (with the measured values), the readings}."""
    srec, lrec = stacked[2], line[2]
    cs, cl = platform_contrast(stacked), platform_contrast(line)
    why = []
    dark = None
    if not srec.get("shown"):
        why.append(f"the stacked mark reaches no gate (best {srec.get('best_tried')}:1)")
    else:
        if lrec.get("shown"):
            dark = darker_than(stacked[0], line[0], [stacked[3], line[3]])
            if dark["px"]:
                why.append(f"the photograph is darker than with the one-line mark on {dark['px']} px "
                           f"({dark['share_pct']} % of the frame, up to {dark['max_luma']} luma; treatment "
                           + ", ".join(f"{k} {srec.get(k)} vs {lrec.get(k)}" for k in
                                       ("scrim_peak", "light_lift", "levels_ceiling") if srec.get(k) != lrec.get(k))
                           + ")")
        if cl is not None and (cs is None or cs < cl - STACK_NOISE):
            why.append(f"it reads {cs} after the re-encode against the one-line mark's {cl}")
    return {"ok": not why, "why": "; ".join(why), "platform": [cs, cl], "darker": dark,
            "treatment": {k: [srec.get(k), lrec.get(k)] for k in ("scrim_peak", "light_lift", "levels_ceiling",
                                                                  "reach", "halo")}}


class StackPlate:
    """The stacked form's name: one TextPlate per line, planned and judged as ONE element (the gate reads the worse
    line); what a TextPlate's callers read (draw, measure, box, halo, contrast, record) over both."""

    def __init__(self, plates, text: str):
        self.plates, self.text = list(plates), text
        first = self.plates[0]
        self.font, self.fill, self.xy, self.anchor = first.font, first.fill, first.xy, first.anchor
        self.track, self.light = first.track, first.light
        self.contrast = None

    @property
    def empty(self) -> bool:
        return all(p.empty for p in self.plates)

    @property
    def box(self):
        bs = [p.box for p in self.plates if not p.empty]
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))

    @property
    def halo(self) -> float:
        return max(float(p.halo or 0.0) for p in self.plates)

    @property
    def contrast_unaided(self):
        vals = [p.contrast_unaided for p in self.plates if p.contrast_unaided is not None]
        return min(vals) if vals else None

    def draw(self, im: Image.Image, alpha: float = 1.0, dy: int = 0) -> Image.Image:
        for p in self.plates:
            im = p.draw(im, alpha, dy)
        return im

    def draw_halo(self, im: Image.Image, alpha: float = 1.0, dy: int = 0) -> Image.Image:
        for p in self.plates:
            im = p.draw_halo(im, alpha, dy)
        return im

    def _min(self, fn) -> float | None:
        vals = [v for v in (fn(p) for p in self.plates if not p.empty) if v is not None]
        return min(vals) if vals else None

    def measure(self, im: Image.Image) -> float | None:
        return self._min(lambda p: p.measure(im))

    def measure_ring(self, im: Image.Image) -> float | None:
        return self._min(lambda p: getattr(p, "measure_ring", p.measure)(im))

    def record(self) -> dict[str, Any]:
        rec = self.plates[0].record()
        rec.update(text=self.text, contrast=self.contrast, contrast_unaided=self.contrast_unaided, halo=self.halo,
                   lines=[p.text for p in self.plates], form="stacked")
        return rec


def top_scrim(im: Image.Image, peak: float, reach: float, colour=None) -> Image.Image:
    """An INK gradient from the top edge (alpha `peak` there) easing out by smoothstep to nothing at y `reach`;
    `colour` another fill (the light-ground variant's lift: masthead.colour_dark, bone)."""
    import numpy as np
    if peak <= 0:
        return im
    W, H = im.size
    y = np.arange(H, dtype=np.float32)
    v = np.clip(1 - y / max(1.0, float(reach)), 0, 1)
    ramp = v * v * (3 - 2 * v)
    mask = Image.fromarray(np.round(ramp * 255 * peak).astype(np.uint8).reshape(H, 1)).resize((W, H))
    fill = tuple(colour_of("plate.shade")) if colour is None else tuple(colour)
    layer = Image.new("RGBA", im.size, fill[:3] + (255,))
    layer.putalpha(mask)
    return Image.alpha_composite(im.convert("RGBA"), layer).convert(im.mode)


def _slope_reach(im: Image.Image, reach: float, peak: float, bone, ink, lift: bool = False) -> float:
    """`reach`, lengthened where the top-edge shapes would otherwise step faster than scrim.slope_max on `im`."""
    import numpy as np
    top = np.asarray(im.convert("L").crop((0, 0, im.width, max(1, min(im.height, int(reach))))), dtype=np.float32)
    hi, lo = float(np.percentile(top, 95)), float(np.percentile(top, 5))
    luma = (lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
    if lift:   # the light variant's bone lift moves the darkest band toward bone
        rise = peak * max(0.0, luma(bone) - lo)
    else:      # the dark scrim moves the brightest band toward INK, and the levels lower it
        rise = peak * max(0.0, hi - luma(ink)) + (255 - tok("scrim.levels_floor")) * hi / 255
    return max(reach, 1.5 * rise / tok("scrim.slope_max"))


def levelled(im: Image.Image, ceiling: int, reach: float) -> Image.Image:
    """`im` with its output levels scaled to `ceiling` (0-255 -> 0-ceiling) under the top scrim's shape: fully at the
    top edge, easing out by smoothstep to the untouched photograph at y `reach` (no hue changed)."""
    import numpy as np
    W, H = im.size
    lut = [round(v * ceiling / 255) for v in range(256)]
    low = im.convert("RGB").point(lut * 3)
    y = np.arange(H, dtype=np.float32)
    v = np.clip(1 - y / max(1.0, float(reach)), 0, 1)
    mask = Image.fromarray(np.round(v * v * (3 - 2 * v) * 255).astype(np.uint8).reshape(H, 1)).resize((W, H))
    return Image.composite(low, im.convert("RGB"), mask)


def glyph_contrast(ground: Image.Image, plate) -> tuple[float | None, dict[str, Any]]:
    """The worst GLYPH of `plate` (a TextPlate) on `ground` (the pixels the text is drawn on, before it is drawn; the
    plate's own halo is composited first, as it will be): (ratio, UNROUNDED, or None; detail). The ONE per-glyph
    method every text element is judged by (typography.glyph_contrast, planned, over the plate's shaped glyphs:
    measure sweep r7 #4), here for the masthead's planner and gate."""
    import numpy as np
    if plate is None or plate.empty:
        return None, {}
    if isinstance(plate, StackPlate):   # freeze cycle 6: the stacked form's worse line
        got = [g for g in (glyph_contrast(ground, q) for q in plate.plates if not q.empty) if g[0] is not None]
        if not got:
            return None, {}
        worst = min(got, key=lambda g: g[0])
        return worst[0], {**worst[1], "glyphs": sum(int(g[1].get("glyphs") or 0) for g in got)}
    under = plate.under(plate._crop(ground.convert("RGB")), plate.halo)
    worst, detail = typography_glyph_contrast(np.asarray(under.convert("RGB")), plate.glyphs, (0, 0), plate.fill,
                                              drawn=False, parts=plate.glyph_parts())
    if "worst_glyph_x" in detail:
        detail["worst_glyph_x"] += int(plate.origin[0])
    return worst, detail


def window_contrast(im: Image.Image, plate) -> float | None:
    """The worst ring contrast of `plate` on the composed pixels `im`, window by window along the name (round 2): the
    element's 2-10 px ring cut into windows half a cap wide, one every quarter cap, each window's
    worse tail BY THE RATIO (any fill, sweep r7 #3) against the glyph colour, UNROUNDED: it reads the wider ring the glyph
    surround does not (judge)."""
    import cv2
    import numpy as np
    if plate is None or plate.empty:
        return None
    if isinstance(plate, StackPlate):   # freeze cycle 6: the stacked form's worse line
        vals = [v for v in (window_contrast(im, q) for q in plate.plates) if v is not None]
        return min(vals) if vals else None
    ox, oy = (int(v) for v in plate.origin)
    h, w = plate.glyphs.shape
    rgb = np.asarray(im.convert("RGB"))[max(0, oy):oy + h, max(0, ox):ox + w]
    g = (plate.glyphs[max(0, -oy):max(0, -oy) + rgb.shape[0], max(0, -ox):max(0, -ox) + rgb.shape[1]] > 127)
    g = g.astype(np.uint8)
    ring = cv2.dilate(g, np.ones((21, 21), np.uint8)) - cv2.dilate(g, np.ones((5, 5), np.uint8))
    ch = max(8, cap_height(plate.font))
    win, step = max(8, round(0.5 * ch)), max(4, round(0.25 * ch))
    lt = rel_luminance(plate.fill)
    worst = None
    for x0 in range(0, g.shape[1], step):
        if int(g[:, x0:x0 + win].sum()) < GLYPH_MIN_PX:
            continue
        bg = rgb[:, x0:x0 + win][ring[:, x0:x0 + win] > 0]
        if len(bg) < 50:
            continue
        r = _tail(_lin(bg), lt, RING_PCT)       # the worse tail by the ratio, any fill (sweep r7 #3); unrounded
        if worst is None or r < worst:
            worst = r
    return worst


def judge_detail(ground: Image.Image, plate) -> dict[str, float | None]:
    """Every reading the gate takes of the name, UNROUNDED, so a record can say which one bound: `glyph`
    (glyph_contrast, the ground under each glyph before it is drawn), `drawn` (TextPlate.measure on the composed
    pixels: the whole 2-10 px ring and each glyph's ink as drawn against its surround) and `window`
    (window_contrast, the 2-10 px ring half a cap at a time)."""
    if plate is None or plate.empty:
        return {"glyph": None, "drawn": None, "window": None}
    composed = plate.draw(ground)
    return {"glyph": glyph_contrast(ground, plate)[0], "drawn": plate.measure(composed),
            "window": window_contrast(composed, plate)}


def judge(ground: Image.Image, plate) -> float:
    """The element's ratio as judged, UNROUNDED: the lowest reading of judge_detail. The windowed ring stays in the
    minimum (lane MEASURE r7, real-runs sweep (b)): it reads ground 5-10 px from the ink that the glyph surround
    (1..4 px) does not, and on a bright sky with a dark mass under some letters (tests/test_brand_system_r6.py) it is
    the reading that binds, 0.25-0.42 under the glyph and whole-ring readings; on the round-2/3 adversaries it adds
    nothing the grouped per-glyph method misses."""
    vals = [v for v in judge_detail(ground, plate).values() if v is not None]
    return min(vals) if vals else 0.0


def mark_geometry(x0: float, baseline: float, size: float):
    """(the diamond's four points, the masthead spec) for a masthead whose diamond starts at `x0`."""
    spec = masthead_spec(size)
    r = spec["mark_r"]
    cx, cy = x0 + r, baseline - cap_height(font_for(size)) / 2
    return [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], spec


MARK_MIN_PX = 12   # a part of the mark (its gold fill, its INK edge) with fewer visible pixels than this does not count


def mark_contrast(before: Image.Image, after: Image.Image, diamond, edge: int, fill=None,
                  edge_colour: Any = "INK") -> tuple[float, dict[str, int]]:
    """The mark's non-text contrast (WCAG 1.4.11) measured on the pixels it ACTUALLY changed (round 5: an edge as wide
    as the radius left no gold, and an INK edge on an INK ground is no mark at all): (ratio, visible px per part).
    The changed pixels inside the diamond grown by its edge are split by colour into the gold fill and the INK edge;
    a part with at least MARK_MIN_PX visible pixels counts: the edge against the brightest of the ground around the
    mark (90th percentile of a ring 2-10 px out, on `before`), the fill against the darkest (10th). The ratio is the
    better counting part's, 1.0 when no part is visible. `fill` (default brand.GOLD) and `edge_colour` (default
    brand.INK; None: a mark drawn without an edge) are the colours it was drawn in."""
    import cv2
    import numpy as np
    # round 7: measured on the mark's own neighbourhood (its box grown past the ring), never the whole frame: the same
    # pixels, at a fraction of the cost (the end card verifies every opaque frame)
    xs, ys = [x for x, _ in diamond], [y for _, y in diamond]
    pad = int(edge) + 16
    box = (max(0, int(min(xs)) - pad), max(0, int(min(ys)) - pad),
           min(before.width, int(max(xs)) + pad + 2), min(before.height, int(max(ys)) + pad + 2))
    if box[2] <= box[0] or box[3] <= box[1]:
        return 1.0, {"fill": 0, "edge": 0}
    before, after = before.crop(box), after.crop(box)
    diamond = [(x - box[0], y - box[1]) for x, y in diamond]
    m = Image.new("L", before.size, 0)
    ImageDraw.Draw(m).polygon(diamond, fill=255)
    g = (np.asarray(m) > 127).astype(np.uint8)
    if not g.any():
        return 1.0, {"fill": 0, "edge": 0}
    k = 2 * int(edge) + 3
    region = cv2.dilate(g, np.ones((k, k), np.uint8)) > 0
    b = np.asarray(before.convert("RGB")).astype(np.int16)
    a = np.asarray(after.convert("RGB")).astype(np.int16)
    changed = region & (np.abs(a - b).max(axis=2) > 8)
    gold = np.array(brand.GOLD if fill is None else fill, np.int16)
    if edge_colour is None:
        near_gold = np.ones(changed.shape, bool)
    else:
        ink = np.array(brand.INK if edge_colour == "INK" else edge_colour, np.int16)
        near_gold = np.abs(a - gold).sum(axis=2) < np.abs(a - ink).sum(axis=2)
    parts = {"fill": changed & near_gold, "edge": changed & ~near_gold}
    counts = {name: int(mask.sum()) for name, mask in parts.items()}
    rg = region.astype(np.uint8)
    ring = (cv2.dilate(rg, np.ones((21, 21), np.uint8)) - cv2.dilate(rg, np.ones((5, 5), np.uint8))) > 0
    bg = np.asarray(before.convert("RGB"))[ring]
    if len(bg) < 20:
        return 1.0, counts
    lum = _lin(bg)
    hi, lo = float(np.percentile(lum, 90)), float(np.percentile(lum, 10))
    best = 1.0
    if counts["edge"] >= MARK_MIN_PX:
        le = float(np.median(_lin(np.asarray(after.convert("RGB"))[parts["edge"]])))
        best = max(best, (max(le, hi) + 0.05) / (min(le, hi) + 0.05))
    if counts["fill"] >= MARK_MIN_PX:
        lf = float(np.median(_lin(np.asarray(after.convert("RGB"))[parts["fill"]])))
        best = max(best, (max(lf, lo) + 0.05) / (min(lf, lo) + 0.05))
    return round(best, 2), counts


# Freeze cycle 5 (stream PLATES, panel 6 BC r1 / AD r1: on the second palettes the bright cover lost its masthead at
# 5.41, and nothing had asked whether the palette's masthead roles hold on a bright ground at all): a palette is asked
# when the brand is configured (brand.configure -> palette_problems), on four stored grounds from near white to INK,
# through the ruled order and the margin step. A palette whose name cannot be drawn on one of them is refused there
# with the ratios reached, never found out run by run as a missing mark.
VALIDATION_GROUNDS = (("near white", 246, 3.0, 0.0), ("bright stone", 212, 26.0, 1.5), ("mid tone", 128, 30.0, 1.5),
                      ("dark", 24, 6.0, 0.0))   # name, mean level, spread, blur px (a deterministic texture)
VALIDATION_FRAME = (1440, 700, 107, 131, 53.33, 531, 960)   # the carousel's masthead: canvas, x0, baseline, size, reach, room
# Freeze cycle 6 (stream MASTHEAD M3; panel 7 BC r1/r2 BC7-R2-01, 9.3 on both brand runs): the four grounds above all
# accepted the second colour set, whose masthead the board's bright stress ground (row 2, bright Aswan: a near-white sky
# under the name's first glyphs, dark foliage beyond) then withheld at 5.41:1 on every cover and slide it reaches (the
# default draws 5.51 there with the halo exception). A uniform ground never asks for that case: on a near-white ground
# the light variant takes the name, on a dark one bone does; only a SPLIT ground, near white under the first glyphs and
# dark beyond, makes the light variant fail on the dark part while bone needs every ruled step on the bright part.
# BRIGHT_STRESS is that ground, stored (deterministic, no photograph shipped): its verdicts are the real ground's on the
# test palettes (default drawn 5.55 / 5.51 real; second colours withheld 5.49 / 5.41 real; second withheld 5.49 / 5.35
# real on Aswan slide 2) and hold for a bright level 235-246 and a split anywhere over the name's first two glyphs.
BRIGHT_STRESS = ("bright stress (near white under the name's first glyphs, dark beyond)", 246, 40, 220, 6.0, 1.5)
# name, the bright level, the dark level, the split x (canvas px; the ramp 8 px), the spread, blur px


def validation_ground(mean: float, spread: float, blur: float) -> Image.Image:
    import numpy as np
    from PIL import ImageFilter
    w, h = VALIDATION_FRAME[:2]
    rng = np.random.default_rng(20261126)
    a = np.clip(rng.normal(mean, spread, (h, w, 1)).repeat(3, axis=2), 0, 255).astype(np.uint8)
    im = Image.fromarray(a, "RGB")
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


def stress_ground(bright: float, dark: float, split: float, spread: float, blur: float) -> Image.Image:
    """BRIGHT_STRESS's ground on the validation frame: `bright` left of `split`, `dark` right of it (an 8 px ramp),
    a deterministic texture of `spread` levels, blurred by `blur` px."""
    import numpy as np
    from PIL import ImageFilter
    w, h = VALIDATION_FRAME[:2]
    rng = np.random.default_rng(20261126)
    t = np.clip((np.arange(w) - split) / 8.0 + 0.5, 0.0, 1.0)
    level = bright * (1 - t) + dark * t
    a = np.clip(level[None, :, None] + rng.normal(0, spread, (h, w, 1)), 0, 255).repeat(3, axis=2).astype(np.uint8)
    im = Image.fromarray(a, "RGB")
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


_palette_checked: dict[tuple, tuple[str, ...]] = {}

# Captype c8 round 9 (lander ruling on round 8: "a waived gate is a hidden failure"; fix the masthead-palette check by
# construction with a margin, 5.6 or more). ROOT CAUSE of the second palettes' 5.49: on BRIGHT_STRESS the name crosses
# from near white onto the dark part (level 40), so bone cannot reach the gate (5.16 with every ruled step) and the
# light variant carries it: the name in INK on the bone LIFT, which is capped at scrim.masthead_peak (0.60). Its worst
# glyph stands over the dark part, where the lifted ground is 0.6 x BONE over level 40. The red/blue swap gives that
# pair a lighter INK (18, 14, 11), Y 0.0047 against the default's 0.0043, and a dimmer BONE (226, 237, 243), Y 0.831
# against 0.850 (the lifted ground darker): INK on the lifted ground reads 5.49, the default's pair 5.62. Measured
# swaps on the stress ground: second with the default's INK 5.53, with its BONE 5.58, with both 5.62.
# CONSTRUCTION: the light variant's name colour is the palette's masthead.colour_light (INK) moved toward black in
# linear light (its hue kept) by the least amount that makes it reach contrast.masthead_palette on every stored LIGHT
# ground (mean >= LIGHT_GROUND_MIN: near white, bright stone, and the stress ground) under the full lift. The lifted
# ground does not depend on the ink (the lift is bone; the light variant takes no halo), so the judged ratio scales as
# 1 / (Y_ink + 0.05): the ink's luminance is computed from the reading, then checked (1 % further at a time, if the
# 8-bit rounding leaves it short). A palette that holds the bar already keeps INK untouched (the default: 16.97 /
# 11.68 / 5.62); one that no ink down to black lifts to the bar keeps INK and is refused by palette_problems. Nothing
# else moves: the lift, the peak, the halo caps, bone and every other use of INK are unchanged.
LIGHT_GROUND_MIN = 200
_light_inks: dict[tuple, tuple[tuple, dict[str, Any]]] = {}


def _light_grounds() -> list[tuple[str, Image.Image]]:
    out = [(name, validation_ground(mean, spread, blur)) for name, mean, spread, blur in VALIDATION_GROUNDS
           if mean >= LIGHT_GROUND_MIN]
    return out + [(BRIGHT_STRESS[0], stress_ground(*BRIGHT_STRESS[1:]))]


def _light_full_lift(ground: Image.Image, ink) -> float:
    """The light variant's judged ratio on `ground` (the validation frame, one line) under the FULL lift, in `ink`."""
    from .typography import plan_text
    w, h, x0, base, size, reach, room = VALIDATION_FRAME
    size = next((s for s in fit_ladder(size) if form_width(s, "line") <= room + 1e-9), size)
    font, spec = font_for(size), masthead_spec(size)
    xy = (x0 + 2 * spec["mark_r"] + spec["gap"], base)
    peak, bone = tok("scrim.masthead_peak"), colour_of("masthead.colour_dark")
    g = top_scrim(ground.convert("RGB"), peak, _slope_reach(ground, float(reach), peak, bone, ink, True), bone)
    q = plan_text(g, xy, brand.MASTHEAD, font, tuple(ink), "ls", spec["track"],
                  target=tok("contrast.masthead_target"), min_halo=0.0, max_halo=0.0)
    return judge(g, q)


def light_ink_record() -> dict[str, Any]:
    """The active palette's light-variant name colour and its measures: {"rgb", "from", "factor", "bar", "readings"
    (ground -> ratio with the palette's own colour under the full lift), "after" (the same with rgb), "ok"}."""
    light_ink()
    return dict(_light_inks[_palette_key(brand.active())][1])


def light_ink():
    """The light variant's name colour for the active palette (LIGHT_GROUND_MIN's note), derived once per palette."""
    key = _palette_key(brand.active())
    if key not in _light_inks:
        _light_inks[key] = _derive_light_ink()
    return _light_inks[key][0]


def _derive_light_ink():
    ink = tuple(colour_of("masthead.colour_light"))
    bar = tok("contrast.masthead_palette")
    rec: dict[str, Any] = {"from": ink, "rgb": ink, "factor": 1.0, "bar": bar, "ok": True}
    if _palette_key(brand.active()) == _palette_key(brand.DEFAULT_BRAND):   # held by the corpus proof (5.62 worst)
        return ink, rec
    grounds = _light_grounds()
    readings = {name: _light_full_lift(g, ink) for name, g in grounds}
    rec["readings"] = {k: round(v, 3) for k, v in readings.items()}
    if min(readings.values()) >= bar:
        return ink, rec

    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    def enc(y):
        s = 12.92 * y if y <= 0.0031308 else 1.055 * y ** (1 / 2.4) - 0.055
        return max(0, min(255, int(s * 255)))   # rounded DOWN: never lighter than asked

    y_ink = 0.2126 * lin(ink[0]) + 0.7152 * lin(ink[1]) + 0.0722 * lin(ink[2])
    y_need = min((y_ink + 0.05) * r / bar - 0.05 for r in readings.values())
    f = max(0.0, y_need / y_ink) if y_ink > 0 else 0.0
    while True:
        c = tuple(enc(lin(v) * f) for v in ink)
        after = {name: _light_full_lift(g, c) for name, g in grounds}
        if min(after.values()) >= bar or f <= 0.0:
            break
        f = max(0.0, f - 0.01)
    rec.update(factor=round(f, 4), after={k: round(v, 3) for k, v in after.items()})
    if min(after.values()) < bar:
        rec["ok"] = False   # no ink down to black reaches the bar: INK kept, and palette_problems refuses
        return ink, rec
    rec["rgb"] = c
    return c, rec


def _palette_key(cfg) -> tuple:
    """The roles the palette check reads (its cache key)."""
    return (str(cfg.text.get("masthead")),
            tuple(sorted((k, tuple(v) if not isinstance(v, str) else v) for k, v in cfg.palette.items())),
            tuple(sorted((k, str(v)) for k, v in cfg.system.items()
                         if k.startswith(("masthead.", "plate.shade", "halo.step")))),
            str(cfg.font("masthead")))


def palette_problems(config) -> list[str]:
    """Why `config`'s masthead cannot be drawn on a stored ground ([]: on every one its name reaches the gate through
    the ruled order): one line per ground it fails on, with the best ratio each variant reached. A name that does
    not fit the carousel's room is the fit ladder's refusal, not the palette's, and is not listed here."""
    key = _palette_key(config)
    if key == _palette_key(brand.DEFAULT_BRAND):   # the default brand's roles: held by the corpus proof and the tests
        return []
    if key in _palette_checked:
        return list(_palette_checked[key])
    w, h, x0, base, size, reach, room = VALIDATION_FRAME
    bar = tok("contrast.masthead_palette")
    fails, notes = [], []
    with brand.use(config, validate=False):
        grounds = [(name, validation_ground(mean, spread, blur)) for name, mean, spread, blur in VALIDATION_GROUNDS]
        grounds.append((BRIGHT_STRESS[0], stress_ground(*BRIGHT_STRESS[1:])))   # freeze cycle 6 (M3)
        forms = ("line", "stacked") if stack_lines() else ("line",)   # freeze cycle 6: both lockup forms
        for (name, ground), form in ((g, f) for g in grounds for f in forms):
            _, _, rec = plan(ground, x0, base, size, reach=reach, max_width=room, form=form)
            short = not rec.get("shown") or float(rec.get("best_tried") or 0.0) < bar   # round 9: with a margin
            if short and rec.get("fit_floor_px") is None:
                line = (f"masthead on a {name}{'' if form == 'line' else ' (stacked form)'} ground: the name reaches "
                        f"at best {rec.get('best_tried')}:1 ({rec.get('best_step')}; {config.name}: "
                        f"masthead.colour_dark best {rec.get('best_dark')}, masthead.colour_light "
                        f"{tuple(light_ink())} best {rec.get('best_light')}), under the palette bar {bar}:1 "
                        f"(contrast.masthead_palette: the {tok('contrast.masthead_gate')}:1 gate + 0.1)")
                # the one-line form is the brand's mark: refused; the stacked form is a hook remedy that falls back to
                # one line wherever it fails (multi_format: the post's fallback), so its failure is a NOTE
                (fails if form == "line" else notes).append(line)
    _palette_checked[key] = tuple(fails)
    _palette_notes[key] = tuple(notes)
    for n in notes:
        log.info("palette check (stacked form, not a refusal: such posts draw one line): %s", n)
    return fails


_palette_notes: dict[tuple, tuple[str, ...]] = {}


def palette_notes(config) -> list[str]:
    """The stacked form's failures on the stored grounds for `config` (asked by palette_problems; never a refusal)."""
    palette_problems(config)
    return list(_palette_notes.get(_palette_key(config), ()))


MARGIN = 6.0                      # the worst glyph's ratio a drawn masthead should clear (the gate is 5.5)
# the longer top-scrim reaches tried where the ruled order ends short: none. Lander ruling N1 (2026-11-26, review 2 of
# the PLATES c5 fix: no band darkens more of the photograph than base on any surface): the x1.25 / x1.5 / x2 reaches
# darkened 18 dev carousel slides by > 20 luma on 3.9-32.5 % of the frame and lowered a heading the x2 reach reached
# (Tunguska Facebook cover 3.70 -> 3.59); a masthead short of MARGIN is recorded (margin_short), never lengthened
MARGIN_REACH: tuple[float, ...] = ()
MARGIN_REACH_FREE = 1.5           # past this a reach is taken only to draw a withheld name or to leave the halo exception
# (measured on the dev decks: x1.25 keeps 0.72-0.94 of the top half's luma against 0.79-0.95 at the surface's own
# reach; x2 kept 0.57 against 0.77, a fifth of the photograph's top half for a ratio already over the gate)


def plan(im: Image.Image, x0: float, baseline: float, size: float, reach: float | None = None,
         target: float | None = None, max_width: float | None = None, form: str = "line",
         shift: float | None = None, role: str = "masthead") -> tuple[Image.Image, Any, dict[str, Any]]:
    """`plan_at` with MARGIN above the gate (freeze cycle 5, stream PLATES; panel 6, eight of twelve lens-runs: real
    mastheads sat on the 5.5 floor: 5.51 with the halo exception, 5.55, 5.62). Where the ruled order at the surface's
    own reach ends short of the target, is withheld, or needs the halo exception, the same ruled order is solved
    again on a LONGER REACH of the same top-edge gradient (MARGIN_REACH x the reach, the least first): the name then
    stands higher on the ramp, so the ruled peak (scrim.masthead_peak, never raised) gives it more of its strength;
    no other value moves. The first reach whose result reaches the target without the exception is taken; else the
    best of all (drawn before withheld, no exception before an exception, then the ratio). The record says which
    (`margin_step`, `reach`) and, when the drawn name is still under MARGIN, that no step reached it
    (`margin_short`: the recorded ceiling of the ruled steps on that ground)."""
    goal = tok("contrast.masthead_target") if target is None else target
    spec_font = font_for(size)
    asked = baseline + 6 * cap_height(spec_font) if reach is None else float(reach)

    def rank(rec):
        c = float(rec.get("contrast") or 0.0)
        return (bool(rec.get("shown")), not rec.get("halo_exception"), min(c, goal), c)

    def short(rec):
        return (not rec.get("shown")) or rec.get("halo_exception") or float(rec.get("contrast") or 0.0) < goal

    best = plan_at(im, x0, baseline, size, asked, target, max_width, floor=MARGIN, form=form, shift=shift, role=role)
    best[2]["reach"] = round(asked)
    if short(best[2]) and best[2].get("fit_floor_px") is None:      # a group that does not fit its room stays refused
        first = best[2]
        for k in MARGIN_REACH:
            if k > MARGIN_REACH_FREE and best[2].get("shown") and not best[2].get("halo_exception"):
                break   # drawn within the ruled caps: the photograph is not darkened further for margin alone
            trial = plan_at(im, x0, baseline, size, asked * k, target, max_width, floor=MARGIN, form=form,
                            shift=shift, role=role)
            trial[2].update(reach=round(asked * k), margin_step=f"reach x{k:g}",
                            margin_from={"contrast": first.get("contrast"), "shown": first.get("shown"),
                                         "halo_exception": bool(first.get("halo_exception")),
                                         "reach": round(asked)})
            if rank(trial[2]) > rank(best[2]):
                best = trial
            if not short(best[2]):
                break
    rec = best[2]
    if rec.get("shown") and float(rec.get("contrast") or 0.0) < MARGIN:
        rec["margin_short"] = True
        rec["margin_note"] = (f"drawn at {rec.get('contrast')}:1, under the {MARGIN}:1 margin: no ruled step on any "
                              f"reach up to x{(MARGIN_REACH or (1,))[-1]:g} reaches it on this ground (best "
                              f"{rec.get('best_tried')}:1, {rec.get('best_step')})")
    return best


def plan_at(im: Image.Image, x0: float, baseline: float, size: float, reach: float | None = None,
            target: float | None = None, max_width: float | None = None, floor: float | None = None,
            form: str = "line", shift: float | None = None, role: str = "masthead") -> tuple[Image.Image, Any, dict[str, Any]]:
    """(the image with the masthead's ground solved, the name's TextPlate, the record). `x0`: the diamond's left
    point; `baseline`: the name's baseline; `reach`: where the top scrim has eased out (default: baseline + 6 caps);
    `max_width`: the room the group may take (default: the canvas less x0 each side). The record's `contrast` is the
    worst glyph's ratio as judged (`judge`); `best_tried` the best any tried step reached. `shown` False (fail closed)
    when no ruled step reaches the gate or the group does not fit its room: the returned image is then `im` untouched
    and `reason` says why. `form`: "stacked" (freeze cycle 6, M1) sets the name on its two stacked lines
    (stack_lines, one stack_pitch apart, from the same left edge) as ONE element (StackPlate); a one-word name has no
    stacked form and is set on one line."""
    target = tok("contrast.masthead_target") if target is None else target
    gate = tok("contrast.masthead_gate")
    lines = stack_lines() if form == "stacked" else None
    form = "stacked" if lines else "line"
    peak_max, halo_max, halo_step = tok("scrim.masthead_peak"), tok("halo.masthead_max"), tok("halo.step")
    room = (im.width - 2 * x0) if max_width is None else max_width
    asked = size
    fitted = next((s for s in fit_ladder(size) if form_width(s, form) <= room + 1e-9), None)   # the fit ladder
    size = fitted if fitted is not None else size
    font = font_for(size, role)
    spec = masthead_spec(size)
    xy = (x0 + 2 * spec["mark_r"] + spec["gap"], baseline)
    reach = baseline + 6 * cap_height(font) if reach is None else reach

    def mk(ground, fill, **kw):
        """The name's plate on `ground` in this form (a StackPlate of its two lines when stacked)."""
        if not lines:
            return plan_text(ground, xy, brand.MASTHEAD, font, fill, "ls", spec["track"], **kw)
        pitch, top = stack_pitch(size), stack_offset(size, shift)
        return StackPlate([plan_text(ground, (xy[0], xy[1] + top + k * pitch), t, font, fill, "ls", spec["track"],
                                     **kw) for k, t in enumerate(lines)], brand.MASTHEAD)
    bone, ink = colour_of("masthead.colour_dark"), light_ink()
    # round 7 (sweep: an accepted scrim stepped 0.58-0.70 luma/px): the top-edge shapes (dark scrim, light lift,
    # levels) never step faster than scrim.slope_max. Smoothstep's steepest slope is 1.5 x its rise over its reach;
    # the rise is what the shape can move this ground's brightest band (95th percentile luma over the reach) by: the
    # scrim's full alpha toward INK (or the lift's toward bone) plus the levels' drop. A dark ground keeps its reach.
    reach, lift_reach = (_slope_reach(im, float(reach), peak_max, bone, ink, lift) for lift in (False, True))
    bone, ink = colour_of("masthead.colour_dark"), light_ink()
    base = im.convert("RGB")
    width = form_width(size, form)
    rec: dict[str, Any] = {"form": form, **({"lines": list(lines), "stack_shift": STACK_SHIFT if shift is None
                                             else shift} if lines else {}), "variant": "dark", "scrim_peak": 0.0, "halo": 0.0, "size": round(float(size), 1),
                           "size_px": float(size), "size_asked": round(float(asked), 1),
                           "group_width": round(width, 1), "room": round(float(room), 1)}
    if fitted is None:   # round 3, finding 7: never clipped silently: refused below the fit ladder's floor
        floor = fit_ladder(asked)[-1]   # round 6: the TRUE floor (the ladder's exact last step), its width there
        rec.update(shown=False, contrast=None, best_tried=None, short_of_target=True, below_gate=True,
                   fit_floor_px=round(floor, 3), floor_width=round(group_width(floor), 1),
                   reason=(f"masthead not drawn: its group is {group_width(floor):.1f} px wide at the fit ladder's "
                           f"floor ({floor:.1f} px; {width:.1f} px at {asked:.1f} px), its room {room:.1f} px"))
        log.warning("%s", rec["reason"])
        p = mk(base, bone, target=target, max_halo=0.0)
        return base, p, rec
    seen = {"best": 0.0, "step": None, "dark": 0.0, "light": 0.0, "trial": None}   # the best overall and per variant

    def name(ground, fill, halo_cap=0.0, step="", start=0.0, inc=None, goal=None, variant=None):
        """(plate, judged ratio): the least halo (from `start` in `inc` steps, halo.step by default, up to `halo_cap`)
        at which the judged ratio reaches `goal` (the target by default), else the halo that reads best. Every try
        updates the best seen (the record's best_tried)."""
        best = None
        halo = start
        inc = halo_step if inc is None else inc
        goal = target if goal is None else goal
        while True:
            p = mk(ground, fill, target=target, min_halo=halo, max_halo=halo)
            got = judge(ground, p)
            v = variant or ("light" if "light" in step else "dark")   # by the step tried, never by colour (r7)
            if got > seen["best"]:
                seen.update(best=got, step=f"{step} halo {round(halo, 2)}".strip(), trial=(ground, p, v))
            if v == "dark" and not step.startswith("exception") and got > seen.get("dark_ruled", 0.0):
                # the best bone trial within the ruled caps (never an exception halo: that stays the last resort)
                seen.update(dark_ruled=got, dark_trial=(ground, p), dark_step=f"{step} halo {round(halo, 2)}".strip())
            seen[v] = max(seen[v], got)
            if best is None or got > best[1]:
                best = (p, got)
            if got >= goal or halo >= halo_cap - 1e-9 or not p.light:
                break
            halo = min(halo_cap, halo + inc)
        return best

    def light(goal):
        """(plate, ratio, ground, lift) of the light-ground variant (the name in INK) on the least bone LIFT from the
        top edge (the dark scrim's shape and cap, scrim.masthead_peak) at which it reaches `goal`; None if even the
        full lift does not (cycle 0 round 7, preview panel F7: the INK variant was never chosen on near-white)."""
        q, qgot = name(base, ink, step="light variant")
        if qgot >= goal:
            return q, qgot, base, 0.0
        full = top_scrim(base, peak_max, lift_reach, bone)
        q, qgot = name(full, ink, step=f"light variant lift {peak_max}")
        if qgot < goal:
            return None
        lo, hi = 0.0, peak_max
        for _ in range(SCRIM_STEPS):
            mid = (lo + hi) / 2
            ok = name(top_scrim(base, mid, lift_reach, bone), ink, step=f"light variant lift {mid:.3f}")[1] >= goal
            lo, hi = (lo, mid) if ok else (mid, hi)
        g = top_scrim(base, hi, lift_reach, bone)
        q, qgot = name(g, ink, step=f"light variant lift {hi:.3f}")
        return q, qgot, g, round(hi, 3)

    def take_light(found):
        nonlocal p, got, ground
        p, got, ground, lift = found
        rec.update(variant="light", scrim_peak=0.0, light_lift=lift)
        rec.pop("levels_ceiling", None)

    p, got = name(base, bone, step="bone")
    ground = base
    if got < target:
        top = top_scrim(base, peak_max, reach)
        if name(top, bone, step=f"scrim {peak_max}")[1] >= target:   # the least peak that reaches the target
            lo, hi = 0.0, peak_max
            for _ in range(SCRIM_STEPS):
                mid = (lo + hi) / 2
                ok = name(top_scrim(base, mid, reach), bone, step=f"scrim {mid:.3f}")[1] >= target
                lo, hi = (lo, mid) if ok else (mid, hi)
            ground = top_scrim(base, hi, reach)
            rec["scrim_peak"] = round(hi, 3)
            p, got = name(ground, bone, step=f"scrim {hi:.3f}")
        else:                                                 # the full peak, then the halo it allows
            ground, rec["scrim_peak"] = top, peak_max
            p, got = name(ground, bone, halo_max, step=f"scrim {peak_max}")
    if got < target and rec["scrim_peak"] >= peak_max:
        # F7 (round 7): where bone under the full dark scrim and its halo stays short of the target, the light-ground
        # variant on its least lift is taken when IT reaches the target (it reads better; ruling 1: INK only on light
        # grounds, and only a light ground lets INK reach the target under a lift within the scrim's cap)
        found = light(target)
        if found is not None:
            take_light(found)
    if got < target and rec["scrim_peak"] >= peak_max:
        # Park step 5 (2026-11-04), within the rulings: under the same top-edge shape, the ground's highlights are
        # levelled down (no hue changed, the peak stays 0.60 and the halo 0.16): the least change that reaches the
        # target, else the least that reaches the gate. Only where the 0.60 scrim and the halo left the name short.
        met = None
        for ceiling in range(255 - LEVELS_STEP, tok("scrim.levels_floor") - 1, -LEVELS_STEP):
            trial = top_scrim(levelled(base, ceiling, reach), peak_max, reach)
            q, qgot = name(trial, bone, halo_max, step=f"scrim {peak_max} levels {ceiling}")
            if qgot >= gate and met is None:
                met = (ceiling, trial, q, qgot)
            if qgot >= target:
                met = (ceiling, trial, q, qgot)
                break
        if met is not None and met[3] > got:
            rec["levels_ceiling"], ground, p, got = met
    # captype c8 round 10 (lander ruling on round 9: the light variant was drawn 5.53 on its least lift reaching the
    # 5.5 gate while its palette is built to hold 5.6): where the name is still under contrast.masthead_palette, the
    # light-ground variant is taken on its least lift reaching THAT bar as drawn (light_ink makes the full lift reach
    # it on every stored light ground); a ground where the full lift does not reach it falls back to the gate, as before
    drawn_bar = max(gate, tok("contrast.masthead_palette"))
    if got < drawn_bar:
        found = light(drawn_bar)
        if found is not None and found[1] > got:
            take_light(found)
    if got < gate:                         # bone cannot reach the gate: the light-ground variant, on its least lift
        found = light(gate)
        if found is not None:
            take_light(found)
        else:
            q, qgot = name(base, ink, step="light variant")
            if qgot > got:
                p, ground, got = q, base, qgot
                rec.update(variant="light", scrim_peak=0.0, light_lift=0.0)
                rec.pop("levels_ceiling", None)
    rec["halo_exception"] = False
    if got < gate:
        # Operator ruling 4 (2026-11-16): only where no ruled step within scrim 0.60 / halo 0.16 (and the light
        # variant) reached the gate, the bone name may take a halo above HALO_CAP up to HALO_EXCEPTION_CAP: the LEAST
        # halo (halo.exception_step steps) at which it reaches the gate, on the least levelled ground at that halo.
        inc = tok("halo.exception_step")
        trials = [(None, top_scrim(base, peak_max, reach))] + [
            (c, top_scrim(levelled(base, c, reach), peak_max, reach))
            for c in range(255 - LEVELS_STEP, tok("scrim.levels_floor") - 1, -LEVELS_STEP)]
        halos, h = [], halo_max + inc
        while h <= HALO_EXCEPTION_CAP + 1e-9:
            halos.append(min(h, HALO_EXCEPTION_CAP))
            h += inc
        found = None
        for h in halos:
            for ceiling, trial in trials:
                q, qgot = name(trial, bone, h, step=f"exception scrim {peak_max} levels {ceiling or 255}",
                               start=h, goal=gate)
                if qgot >= gate:
                    found = (ceiling, trial, q, qgot)
                    break
            if found:
                break
        if found:
            ceiling, ground, p, got = found
            rec.update(variant="dark", scrim_peak=peak_max, halo_exception=True,
                       halo_exception_cap=HALO_EXCEPTION_CAP)
            rec.pop("levels_ceiling", None)
            if ceiling is not None:
                rec["levels_ceiling"] = ceiling
            log.info("masthead: halo exception (ruling 4): halo %.2f reaches %.2f:1", p.halo, got)
    if got < gate and seen["best"] >= gate and seen["trial"] is not None:
        # round 7 (sweep r7 measure #10): a trial that reached the gate is never discarded because a later step of
        # the path worsened (the steps are not monotonic on every ground): the best trial is drawn, and says which
        ground, p, v = seen["trial"]
        got = seen["best"]
        rec.update(variant=v, best_trial_taken=seen["step"])
    elif (floor is not None and gate <= got < floor and rec["variant"] == "dark"
          and seen.get("dark_ruled", 0.0) > got and seen.get("dark_trial") is not None):
        # freeze cycle 5 (`floor`, the margin): nor is a drawn bone name left under the margin while a ruled bone
        # trial of the same path read better (the same variant: INK stays for light grounds, ruling 1)
        ground, p = seen["dark_trial"]
        got = seen["dark_ruled"]
        rec.update(best_trial_taken=seen["dark_step"], halo_exception=False)
    _, detail = glyph_contrast(ground, p)
    rec.update(halo=p.halo, contrast=round(got, 2), contrast_whole=p.measure(p.draw(ground)),
               contrast_unaided=p.contrast_unaided, best_tried=round(seen["best"], 2), best_step=seen["step"],
               best_dark=round(seen["dark"], 2), best_light=round(seen["light"], 2),
               glyphs=detail.get("glyphs"), worst_glyph_x=detail.get("worst_glyph_x"),
               short_of_target=got < target, below_gate=got < gate, shown=got >= gate)
    if got < gate:                                            # fail closed: never drawn under the gate
        rec["contrast"] = round(seen["best"], 2)              # a refusal reports the best any step reached
        rec["reason"] = (f"masthead not drawn: its worst glyph reaches at best {seen['best']:.2f}:1 ({seen['step']}) "
                         f"after every ruled step (scrim peak {peak_max}, halo {halo_max}, levels floor "
                         f"{tok('scrim.levels_floor')}, light variant, halo exception up to {HALO_EXCEPTION_CAP}), "
                         f"under the {gate}:1 gate (bone best "
                         f"{seen['dark']:.2f}, INK best {seen['light']:.2f})")
        log.warning("%s", rec["reason"])
        return base, p, rec
    p.contrast = round(got, 2)       # what the element's record reports: its ratio as judged (the worst glyph)
    return ground, p, rec


def draw_mark(d: ImageDraw.ImageDraw, diamond, edge: int, alpha: int | None = None, fill=None,
              edge_colour: Any = "INK") -> None:
    """THE drawer of the brand's mark (cycle 0 round 6: every surface draws it here, after `verify` passed it): the
    fill first (brand.GOLD by default), then the edge over it (brand.INK; None: no edge), so the edge survives on a
    gold ground. `alpha` (0-255) draws on an RGBA layer at that opacity; None draws opaque RGB."""
    fill = brand.GOLD if fill is None else tuple(fill)
    edge_colour = brand.INK if edge_colour == "INK" else edge_colour
    if alpha is None:
        d.polygon(diamond, fill=fill)
        if edge_colour is not None:
            d.polygon(diamond, outline=edge_colour, width=edge)
    else:
        d.polygon(diamond, fill=(*fill[:3], int(alpha)))
        if edge_colour is not None:
            d.polygon(diamond, outline=(*tuple(edge_colour)[:3], int(alpha)), width=edge)


def plan_on(ground: Image.Image, xy, anchor: str, font, track: float, text: str | None = None
            ) -> tuple[Any, float, dict[str, Any]]:
    """The name planned on a ground the masthead cannot scrim (the end card's, which moves): (plate, judged ratio,
    record). The same ruled order as `plan` without the ground steps: bone at the least halo (halo.step steps up to
    HALO_CAP) that reaches the target, else its best; under the gate, the light-ground variant (masthead.colour_light);
    still under it, the ruling-4 exception (the least halo above HALO_CAP up to HALO_EXCEPTION_CAP that reaches the
    gate). The record carries the variant, the halo, halo_exception and the best of EVERY trial (round 7: a failed
    exception search kept its first ratio)."""
    from .typography import plan_text
    text = brand.MASTHEAD if text is None else text
    target, gate = tok("contrast.masthead_target"), tok("contrast.masthead_gate")
    bone, ink = colour_of("masthead.colour_dark"), light_ink()
    cap, step, inc = tok("halo.masthead_max"), tok("halo.step"), tok("halo.exception_step")
    seen: dict[str, Any] = {"best": 0.0, "step": None, "dark": 0.0, "light": 0.0}

    def at(fill, halo, variant, label):
        q = plan_text(ground, xy, text, font, fill, anchor, track, target=target, min_halo=halo, max_halo=halo)
        g = judge(ground, q)
        if g > seen["best"]:
            seen.update(best=g, step=f"{label} halo {round(halo, 2)}")
        seen[variant] = max(seen[variant], g)
        return q, g

    best, halo = None, 0.0
    while True:
        q, g = at(bone, halo, "dark", "bone")
        if best is None or g > best[1]:
            best = (q, g, halo)
        if g >= target or halo >= cap - 1e-9 or not q.light:
            break
        halo = min(cap, halo + step)
    p, got, _ = best
    rec: dict[str, Any] = {"variant": "dark", "halo_exception": False}
    if got < gate:
        q, g = at(ink, 0.0, "light", "light variant")
        if g > got:
            p, got = q, g
            rec["variant"] = "light"
    if got < gate:
        h = cap + inc
        while h <= HALO_EXCEPTION_CAP + 1e-9:
            q, g = at(bone, min(h, HALO_EXCEPTION_CAP), "dark", "exception")
            if g >= gate:
                p, got = q, g
                rec.update(variant="dark", halo_exception=True, halo_exception_cap=HALO_EXCEPTION_CAP)
                break
            h += inc
    rec.update(halo=p.halo, best_tried=round(seen["best"], 2), best_step=seen["step"],
               best_dark=round(seen["dark"], 2), best_light=round(seen["light"], 2))
    return p, got, rec


def exception_plate(ground: Image.Image, plate_at) -> tuple[Any, float] | None:
    """Operator ruling 4 (2026-11-16) for a surface whose ground the masthead cannot scrim (the end card's, which
    moves): (plate, judged ratio) at the LEAST halo above HALO_CAP, in halo.exception_step steps up to
    HALO_EXCEPTION_CAP, at which `plate_at(halo)` (the name planned at exactly that halo) reaches the gate on
    `ground`; None when none does. Only for a name that missed the gate within HALO_CAP."""
    gate, inc = tok("contrast.masthead_gate"), tok("halo.exception_step")
    h = tok("halo.masthead_max") + inc
    while h <= HALO_EXCEPTION_CAP + 1e-9:
        p = plate_at(min(h, HALO_EXCEPTION_CAP))
        got = judge(ground, p)
        if got >= gate:
            return p, got
        h += inc
    return None


def verify(ground: Image.Image, plate, diamond, edge: int, rec: dict[str, Any], *, judged: float | None = None,
           width: float | None = None, room: float | None = None, fill=None,
           edge_colour: Any = "INK") -> Image.Image | None:
    """THE masthead gate (cycle 0 round 6, adversary r5-1: the end card had its own and passed a 1.38:1 mark): every
    masthead on every surface passes here before its name or its mark is drawn. In order: the group fits its room
    (`width` <= `room`, when given); the name, judged as `judge` judges it (`judged` when the planner already did),
    reaches contrast.masthead_gate; the mark, drawn by `draw_mark` over the name on `ground`, reaches contrast.mark on
    the pixels it actually changed (`mark_contrast`). Returns the ground with the name and the mark drawn at full
    strength, or None (fail closed) with `rec` saying why; `rec` gets shown, contrast, mark_contrast and mark_px."""
    gate, mark_gate = tok("contrast.masthead_gate"), tok("contrast.mark")
    rec["shown"] = False
    got = judge(ground, plate) if judged is None else judged
    rec["contrast"] = round(got, 2)
    if width is not None and room is not None and width > room + 1e-9:
        rec["reason"] = f"masthead not drawn: its group is {width} px wide, its room {room} px"
        log.warning("%s", rec["reason"])
        return None
    xs, ys = [x for x, _ in diamond], [y for _, y in diamond]
    bx = plate.box if not plate.empty else (min(xs), min(ys), max(xs), max(ys))
    gx0, gy0 = min(bx[0], min(xs) - edge), min(bx[1], min(ys) - edge)
    gx1, gy1 = max(bx[2], max(xs) + edge), max(bx[3], max(ys) + edge)
    if gx0 < 0 or gy0 < 0 or gx1 > ground.width or gy1 > ground.height:   # round 7: never a clipped masthead
        rec["reason"] = (f"masthead not drawn: its group ({gx0:.0f}, {gy0:.0f}, {gx1:.0f}, {gy1:.0f}) runs off the "
                         f"{ground.width}x{ground.height} canvas")
        log.warning("%s", rec["reason"])
        return None
    cap = HALO_EXCEPTION_CAP if rec.get("halo_exception") else tok("halo.masthead_max")
    if float(getattr(plate, "halo", 0.0) or 0.0) > cap + 1e-9:   # the caps are the gate's, not only the planner's
        rec["reason"] = (f"masthead not drawn: its halo {plate.halo} is over the {cap} cap"
                         + (" (the ruling-4 exception's ceiling)" if rec.get("halo_exception") else ""))
        log.warning("%s", rec["reason"])
        return None
    if got < gate:
        rec["reason"] = (f"masthead not drawn: its worst glyph reaches {got:.2f}:1, under the {gate}:1 gate")
        log.warning("%s", rec["reason"])
        return None
    out = plate.draw(ground.convert("RGB"))
    before = out.copy()
    draw_mark(ImageDraw.Draw(out), diamond, edge, fill=fill, edge_colour=edge_colour)
    rec["mark_contrast"], rec["mark_px"] = mark_contrast(before, out, diamond, edge, fill, edge_colour)
    if rec["mark_contrast"] < mark_gate:
        rec["reason"] = (f"masthead not drawn: its mark reaches {rec['mark_contrast']:.2f}:1 on its visible pixels "
                         f"{rec['mark_px']}, under the {mark_gate}:1 mark gate")
        log.warning("%s", rec["reason"])
        return None
    rec["shown"] = True
    return out


def draw(im: Image.Image, x0: float, baseline: float, size: float, reach: float | None = None,
         target: float | None = None, max_width: float | None = None, form: str = "line",
         shift: float | None = None, role: str = "masthead") -> tuple[Image.Image, Any, dict[str, Any], tuple[int, int, int, int] | None]:
    """The masthead drawn: (image, the name's plate, the record, the group's box including the diamond). When the
    record says `shown: False` (no ruled step reaches the gate, or the group does not fit its room) the image comes
    back untouched, the plate is None and the box is None. `form`: "line" or "stacked" (freeze cycle 6, M1: the
    diamond centred on the stack's cap block, placed by stack_offset)."""
    mode = im.mode
    ground, p, rec = plan(im, x0, baseline, size, reach, target, max_width, form=form, shift=shift, role=role)
    if not rec["shown"]:
        return im, None, rec, None
    size = rec["size_px"]                                     # the size the fit ladder chose
    lift = stack_offset(size, shift) + stack_pitch(size) / 2 if rec.get("form") == "stacked" else 0.0
    diamond, spec = mark_geometry(x0, baseline + lift, size)
    out = verify(ground, p, diamond, spec["edge"], rec, judged=rec["contrast"])
    if out is None:                                           # fail closed: no masthead with an invisible mark
        return im, None, rec, None
    r = spec["mark_r"]
    cx, cy = diamond[0][0], diamond[1][1]
    bx = p.box
    box = (int(min(bx[0], cx - r)), int(min(bx[1], cy - r)), int(max(bx[2], cx + r)), int(max(bx[3], cy + r)))
    rec["box"] = list(box)
    return (out if mode == "RGB" else out.convert(mode)), p, rec, box
