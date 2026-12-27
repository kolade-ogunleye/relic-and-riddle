"""
src/number_card.py
==================
The Reel's number (rc92, graphics redesign release D): one figure, said as the voice says it, stacked on one left edge.

Its hedge on a line of its own, the figure with its unit on the same baseline, then what it counts in one plain phrase.
A span stands on one row, or on two that both start at the edge with a small "to". Every doubt is said once: "Estimated"
beside "About" is not said again, an estimate beside a bound goes to the phrase ("Up to 80%", "..., estimated").

The photograph is whole until the figure. Its own light then falls behind the words, no wider than they need and only
as far as they need it, so no panel is seen; the block stands where the photograph is calmest (calm_place) and is moved,
never made small, for what the picture shows.

The documentary's 16:9 card stays with graphics.render_stat_cards.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import beat_cues, brand, graphic_timing
from . import graphics as g
from .art_direction import push_in
from .calm_place import calmest
from .config import VIDEO_FPS
from .moving_text import Move
from .narrative_hedges import _SMALL
from .typography import TextFitError, cap_height, fit_text, get_font, plan_text

log = logging.getLogger(__name__)

CAP_PX = (300, 170)        # px, the digits' height: at the most, and the least a span on one row may have
CAP_ALONE = 250            # and the least of two or three digits beside their unit; under it the unit goes below
LONG_UNIT = 8              # letters: a span's longer unit ("MEGATONS TNT") stands on its own row
CAP_LEAST = 96             # the least before the card is refused
SPAN_CAP = 170             # and at the most on each of a span's two rows
WORD_PX = (66, 48)         # px: the hedge's line; a span's small "to" is the second
UNIT_SHARE, UNIT_MIN = 0.40, 58     # of the digits' height; px
LINE_PX = (56, 54, 44)     # px: the phrase, at the most and at the least; the last only for one of three lines
WORD_GAP = 0.07            # of the figure's size, between two pieces of a row
HEDGE_AIR, ROW_AIR, LINE_AIR = 28, 26, 40      # px clear under the hedge, between two rows, over the phrase
COMMA, COMMA_AIR = 0.17, 12 # of the digits' height: how far a comma hangs into the row under it; px clear under it
BLOCK = (332, 980)         # px of 1920: the block keeps between these: inside the safe box, well clear of the captions
BLOCK_STEP = 44            # px between two heights tried
HOLDS = brand.TEXT_CONTRAST + 0.1   # read on the graded frame before the clip is encoded (held_on_the_graded_frame)
PLACE = 4.8                # the contrast the words are planned for (the gate's 4.5 is read on the encoded frame)
HALO_MOST = 0.16           # the letters' own shadow (the system's cap): the ground is darkened before a glow is drawn
SHADE_STEP, SHADE_MOST = 0.04, 0.90
SHADE_REACH = 36           # px the darkening is full past the words
SHADE_SOFT = 230           # px: how softly it falls away
SHADE_REST = 0.20          # of the darkening, taken by the whole photograph
FLAT_REST, FLAT = 0.62, (3.0, 7.0)     # and by one so flat that a local shade would be seen on it (calm_place's unrest)
RISE = 24.0                # px the words rise as they come in
UNIT_AFTER, LINE_AFTER = 4 / 30, 8 / 30        # s: the unit and the phrase come in this long after the figure

_ESTIMATE = {"est", "estimated", "estimate", "approx", "approximately", "about", "around", "roughly", "some",
             "circa", "an", "c"}
_BOUND = {">": "Over", "<": "Under", "over": "Over", "more than": "More than", "under": "Under",
          "less than": "Less than"}
_UNIT = {"yrs": "years", "yr": "year", "t": "tonnes", "lb": "pounds", "lbs": "pounds", "hrs": "hours"}
_VALUE = re.compile(r"^\s*(?P<pre>[^\d]*?\s*)(?P<lo>\d[\d,.]*(?:st|nd|rd|th)?\+?)"
                    r"(?:\s*(?:[-\u2013]|\bto\b)\s*(?P<mid>(?:nearly|almost|about|over)\s+)?"
                    r"(?P<hi>\d[\d,.]*(?:st|nd|rd|th)?\+?))?"
                    r"\s*(?P<unit>.*?)\s*$", re.IGNORECASE)
_BY_ONE = re.compile(r"[,(]?\s*\bby (?:one|1) estimate\b\)?", re.IGNORECASE)
_EST = re.compile(r"\(\s*est(?:imated|\.)?\s*\)", re.IGNORECASE)


@dataclass(frozen=True)
class Statement:
    """A card's words: the hedge ("Nearly"), the figure or the span's ends, the word before its far end ("to",
    "to nearly"), the unit, and the plain line."""
    hedge: str
    lo: str
    to: str
    hi: str
    unit: str
    line: str

    @property
    def text(self) -> str:
        return " ".join(p for p in (self.hedge, self.lo, self.to, self.hi, self.unit) if p).replace(" %", "%")


# what may stand between a hedge and its digits and belongs to the figure: a currency, a sign, an era
_SIGN = re.compile(r"(?:(?:US|C|A)?\$|[\u00a3\u20ac\u00a5\u20b9]|\bA\.?D\.?|\bCE|\bBCE?|"
                   r"[+\-\u2212\u2013\u00b1])\s*$", re.IGNORECASE)
_KNOWN = _ESTIMATE | {"approximate", "nearly", "almost", "over", "under", "more", "less", "fewer", "than", "at",
                      "least", "most", "up", "to", "as", "early", "late", "many", "much", "no", "just", "well",
                      "perhaps", "probably", "possibly", "likely", "maybe", "only", "exactly", "between", "from",
                      "by", ">", "<", "~", "\u2248", "\u2265", "\u2264"}


def _before(pre: str) -> tuple[str, str]:
    """What stands before the digits as (its hedge, what belongs to the figure): "Est. $" -> ("Est.", "$"),
    "AD " -> ("", "AD "), "Cave " -> ("", "Cave "). Only words that hedge are ever read as one."""
    sign = _SIGN.search(pre)
    mark = sign.group() if sign else ""
    rest = pre[:sign.start()] if sign else pre
    words = re.sub(r"([<>~\u2248\u2265\u2264])", r" \1 ", rest).split()
    k = len(words)
    while k and words[k - 1].lower().strip(".,") in _KNOWN:
        k -= 1
    own = " ".join(words[:k])
    return " ".join(words[k:]), (own + " " if own else "") + mark


def _hedge(words: str) -> tuple[str, bool]:
    """(the hedge as drawn, whether an estimate was said beside a bound): "Est. over" -> ("Over", True)."""
    low = " ".join(words.lower().replace(">", " > ").replace("<", " < ").replace("~", " about ").replace(
        "\u2248", " about ").replace("\u2265", " at least ").replace("\u2264", " up to ").split())
    said = [w for w in re.split(r"[\s.]+", low) if w]
    estimate = any(w in _ESTIMATE for w in said)
    rest = " ".join(w for w in said if w not in _ESTIMATE)
    if not rest:
        by_name = [w for w in said if w in ("est", "estimated")]
        return ("Estimated" if by_name and len(by_name) == len([w for w in said if w != "an"]) else
                "About" if estimate else ""), False
    return _BOUND.get(rest, rest[:1].upper() + rest[1:]), estimate


def statement_of(value: str, label: str) -> Statement:
    """The words of a card (its value as the narration's units give it, and its label), each thing said once."""
    by_one = bool(_BY_ONE.search(value) or _BY_ONE.search(label))
    est = bool(_EST.search(value))
    alone = by_one and bool(_BY_ONE.match(value))                    # the value's own hedge: "By one estimate 73 days"
    value = re.sub(r"\([^)]*\)", " ", _BY_ONE.sub(" ", value))        # a bracketed conversion is a second figure
    m = _VALUE.match(value)
    if m:
        said, mark = _before(m["pre"])
        hedge, beside = _hedge(said)
        lo, hi, unit = mark.replace("-", "\u2212") + m["lo"].rstrip(".,"), (m["hi"] or "").rstrip(".,"), m["unit"]
        to = f"to {m['mid'].strip().lower()}" if m["mid"] else "to" if hi else ""
    else:                                  # a quantity in words: "Thousands", "Some two millennia"
        words = value.split()
        k = 0
        while k < len(words) - 1 and words[k].lower().rstrip(".") in _ESTIMATE | set(_BOUND):
            k += 1
        hedge, beside = _hedge(" ".join(words[:k]))
        two = words[k].lower() in _SMALL and len(words) > k + 1      # "two millennia": a figure and its unit
        lo, to, hi, unit = words[k] if two else " ".join(words[k:]), "", "", " ".join(words[k + 1:]) if two else ""
    if alone and not hedge:
        hedge, by_one = "By one estimate", False
    if est and not hedge:
        hedge = "Estimated"
    beside = beside or est
    unit = " ".join(_UNIT.get(w.lower().rstrip("."), w) for w in unit.split())
    line = " ".join(_BY_ONE.sub(" ", label).split()).strip(" ,")
    if hedge:
        line = re.sub(r"^(?:est\.?|estimated)\s+", "", line, flags=re.IGNORECASE)
    own = hedge != "By one estimate" and bool(_BY_ONE.search(label))      # the phrase says it itself
    if (own or hedge not in ("About", "Estimated", "By one estimate") and (beside or by_one)) \
            and not re.search(r"\bestimated?\b", line, re.IGNORECASE):
        line += ", by one estimate" if by_one else ", estimated"
    return Statement(hedge, lo.upper(), to, hi.upper(), unit.upper(), line[:1].upper() + line[1:])


DIMENSIONS = {"depth", "height", "length", "width", "weight", "diameter", "area", "age", "size", "volume", "distance"}


def plain_words(card: Mapping[str, Any], said: Sequence[str], subject: str) -> dict[str, Any]:
    """The card in the words of its facts (`said`: the sentences of the narration and the fact sheet): "by one
    estimate" where they say it of this figure, what a bare "Depth" is of (`subject`), and whose "remains" were
    counted ("the remains of approximately 7,000 individuals")."""
    from .beat_cues import numbers
    value, label = str(card.get("value") or ""), " ".join(str(card.get("label") or "").split())
    own = {n.value for n in numbers([(w, 0.0) for w in re.sub(r"\([^)]*\)", " ", value).split()])}
    lines = [line for line in said if own and own <= {n.value for n in numbers([(w, 0.0) for w in line.split()])}]
    if any(_BY_ONE.search(line) for line in lines) and re.search(r"\best(?:\.|imated\b)", value, re.IGNORECASE):
        value = " ".join(re.sub(r"\(?\s*\best(?:\.|imated\b)\s*\)?", " ", value, flags=re.IGNORECASE).split())
        if re.match(r"\d", value):
            value = f"By one estimate {value}"
        elif not _BY_ONE.search(label):
            label = f"{label} (by one estimate)"
    bare = re.sub(r"^(?:est\.?|estimated)\s+", "", label, flags=re.IGNORECASE)
    if bare.lower() in DIMENSIONS and subject:
        label = f"{bare} of {subject}"
    for line in lines:
        m = re.search(r"\b(remains|bodies|bones|burials) of (?:\w+ ){0,2}[\d,]+ (\w+)", line, re.IGNORECASE)
        if m and m[1].lower().rstrip("s") in label.lower() and m[2].lower() not in label.lower():
            label = f"{m[1].capitalize()} of {m[2]}"
            break
    return {**card, "value": value, "label": label}


@dataclass(frozen=True)
class Piece:
    kind: str              # "word" (the hedge), "figure", "small" (a span's "to") or "unit"
    text: str
    font: Any
    fill: tuple[int, int, int]
    x: float
    y: float


def _bone() -> tuple[int, int, int]:
    return cast("tuple[int, int, int]", brand.BONE)


def _px_of(cap: float) -> float:
    """The figure face's size whose digits stand `cap` px high."""
    return cap / cap_height(g.figure_font(1000)) * 1000


def _faces(cap: float, unit_cap: float) -> tuple[Any, Any, Any, Any]:
    """The figure's face with digits `cap` px high, its unit's, the hedge's and the small "to"'s."""
    word, small = (get_font(brand.TEXT_FONT, px, weight=700, role="label") for px in WORD_PX)
    return g.figure_font(round(_px_of(cap))), g.figure_font(round(max(UNIT_MIN, _px_of(unit_cap)))), word, small


def _ways(st: Statement) -> list[tuple[list[list[tuple[str, str]]], int, int]]:
    """(the rows of the figure, each its (kind, words); the digits' greatest and least height), best first: a figure
    with its unit beside it, else under it; a span on one row, else on two that share their edge."""
    unit = [("unit", st.unit)] if st.unit else []
    if st.hi:
        whole, near, far = [("figure", st.lo), ("small", st.to), ("figure", st.hi)], st.lo, st.hi
        ways = [([whole + unit], CAP_PX[0], CAP_PX[1])]
        ways += [([whole, unit], CAP_PX[0], CAP_PX[1])] if len(st.unit) > LONG_UNIT else []
        return [*ways, ([[("figure", near), ("small", st.to)], [("figure", far), *unit]], SPAN_CAP, CAP_LEAST)]
    ways = [([[("figure", st.lo), *unit]], CAP_PX[0], CAP_ALONE if len(st.lo) <= 3 else CAP_PX[1])]
    ways += [([[("figure", st.lo)], unit], CAP_PX[0], CAP_PX[1])] if unit else []
    return [*ways, ([[("figure", st.lo), *unit]], CAP_PX[0], CAP_LEAST)]


def set_statement(st: Statement, room: float, most: float = CAP_PX[0]) -> tuple[list[list[Piece]], float, float]:
    """(the rows' pieces from x 0 and the first row's cap top at 0, the height, the digits' height): every row starts
    at the edge. `most`: the digits' greatest height."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    figure = g.figure_font(CAP_LEAST)
    for way, tallest, least in _ways(st):
        for cap in range(int(min(tallest, most)), least - 1, -4):
            figure, unit, word, small = _faces(cap, cap * UNIT_SHARE)
            fonts = {"figure": figure, "unit": unit, "word": word, "small": small}
            rows, y, wide = [], 0.0, 0.0
            hangs = cap * COMMA + COMMA_AIR
            for row in ([[("word", st.hedge)]] if st.hedge else []) + way:
                x, pieces = 0.0, []
                y += cap_height(fonts[row[0][0]]) + (0 if not rows else HEDGE_AIR if rows[-1][0].kind == "word" else
                                                     max(ROW_AIR, hangs * any("," in p.text for p in rows[-1])))
                for j, (kind, text) in enumerate(row):
                    x0, _t, x1, _b = probe.textbbox((0, 0), text, font=fonts[kind], anchor="ls")
                    if j:
                        x += 6 if text.startswith("%") else max(16.0, figure.size * WORD_GAP)
                    gold = kind in ("figure", "unit")
                    pieces.append(Piece(kind, text, fonts[kind], g.figure_fill() if gold else _bone(), x - x0, y))
                    x += x1 - x0
                wide = max(wide, x)
                rows.append(pieces)
            if wide <= room:
                below = max(0.0, hangs - LINE_AIR / 2) if any("," in p.text for p in rows[-1]) else 0.0
                return rows, y + below, float(cap)
    raise TextFitError(st.text, [st.text], figure, room, 3)


def set_line(st: Statement, room: float) -> tuple[list[str], Any]:
    """(the phrase's rows, their face): whole, on two lines at the most, else on three smaller; else TextFitError
    (QF-23: the card is refused, a checked fact is never drawn cut)."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))

    def fitted(rows: int, least: int) -> tuple[list[str], Any]:
        lines, font, _ = fit_text(probe, st.line or " ", cast(str, brand.TEXT_FONT), LINE_PX[0], int(room), rows, least,
                                  weight=700, quiet=True, role="label")
        return lines, font
    try:
        return fitted(2, LINE_PX[1])
    except TextFitError:
        return fitted(3, LINE_PX[2])


def soft_shade(size: tuple[int, int], boxes: Sequence[Sequence[float]], unrest: float | None = None) -> Any:
    """How much of the darkening each pixel takes: 1 on every word, falling away over half the frame to SHADE_REST,
    which the whole photograph takes. Light falling off a scene: it has no edge, no corner and no flat top to see. On a
    flat, pale ground (`unrest` at the words' place: an open sky, a studio wall) there is no detail to hide it: more of
    it is taken by the whole picture, which then only grows darker towards the words."""
    flat = 0.0 if unrest is None else min(1.0, max(0.0, (FLAT[1] - unrest) / (FLAT[1] - FLAT[0])))
    rest = SHADE_REST + (FLAT_REST - SHADE_REST) * flat
    m = Image.new("L", (size[0] // 8, size[1] // 8), 0)
    d = ImageDraw.Draw(m)
    for x0, y0, x1, y1 in boxes:
        grown = (x0 - SHADE_REACH, y0 - SHADE_REACH, x1 + SHADE_REACH, y1 + SHADE_REACH)
        d.rectangle([v / 8 for v in grown], fill=255)
    a = np.asarray(m.filter(ImageFilter.GaussianBlur(SHADE_SOFT / 8)), np.float32) / 255.0
    full = min(float(np.percentile(a[max(0, int(y0 / 8)):int(y1 / 8) + 1, max(0, int(x0 / 8)):int(x1 / 8) + 1], 10))
               for x0, y0, x1, y1 in boxes)
    a = np.tanh(1.5 * a / max(full, 0.05)) / np.tanh(1.5)
    a = np.asarray(Image.fromarray(a).resize(size, Image.Resampling.BICUBIC), np.float32)
    return np.clip(rest + (1 - rest) * a, 0.0, 1.06)[..., None]


def darkened(photo: Any, shade: Any, depth: float) -> Image.Image:
    """The photograph with its light taken down (never a tint laid over it: its hues stay its own)."""
    return Image.fromarray((photo * np.clip(1 - shade * depth, 0.0, 1.0) + 0.5).astype(np.uint8))


def read_at(end: Any, shade: Any, plates: Sequence[Any], depth: float, halo: float) -> tuple[Image.Image, float]:
    """(the photograph with its light taken down by `depth`, the words' least contrast on it), the plates solved
    there."""
    ground = darkened(end, shade, depth)
    return ground, min(float(p.solve(ground, PLACE, max_halo=halo).contrast or 0.0) for p in plates)


def held_on_the_graded_frame(depth: float, darker: Callable[[float], float]) -> float:
    """How far the light is taken down for every word to hold the release gate's contrast on the graded frame, where the
    gate reads it: `darker(depth)` draws the resting picture at that depth and reads it. What was planned is taken a
    step down while it reads under the gate (production, 27 December 2026: a figure planned at 4.8:1 read 4.41:1, and
    the finished Reel was held for it). The gate is never lowered: a card the darkest ground does not carry fails it."""
    low = darker(depth)
    while low < HOLDS and depth < SHADE_MOST:
        depth = min(SHADE_MOST, depth + SHADE_STEP)
        low = darker(depth)
    return depth


def least_as_graded(out: Path, rest: Image.Image, plates: Sequence[tuple[str, Any]]) -> float:
    """The least contrast of the words on the resting picture as the master grades it (g.record_contrast's reading)."""
    rest = g.graded_frame(rest, Path(out).parent / "stage_cache" / "contrast") or rest
    return min((float(v) for _k, p in plates if (v := p.measure(rest)) is not None), default=HOLDS)


def light_for(end: Any, shade: Any, plates: Sequence[Any]) -> tuple[float, Image.Image, float]:
    """(how far the photograph's light is taken down, the ground so darkened, the words' least contrast on it): the
    least at which every word reads with a slight shadow of its own, none where the photograph is dark; the plates are
    left solved on that ground."""
    def read_on(depth: float, halo: float) -> tuple[Image.Image, float]:
        return read_at(end, shade, plates, depth, halo)
    depth = 0.0
    ground, low = read_on(0.0, HALO_MOST)
    if low < PLACE:
        less, depth = 0.0, SHADE_MOST
        while depth - less > SHADE_STEP:
            mid = (less + depth) / 2
            less, depth = (less, mid) if read_on(mid, HALO_MOST)[1] >= PLACE else (mid, depth)
        ground, low = read_on(depth, HALO_MOST)
        if low < PLACE:
            ground, low = read_on(depth, 0.95)
    return depth, ground, low


def _photo(photo: Path | None, width: int, height: int) -> Image.Image:
    if photo and Path(photo).exists():
        from .photo_grade import cover
        return cover(Path(photo), (width, height)).convert("RGB")
    return Image.new("RGB", (width, height), brand.SEA)


def render(card: Mapping[str, Any], out: Path, photo: Path | None, width: int, height: int) -> Path | None:
    """The clip for the beat it is on (beat_cues.current), or its designed six seconds: `card` {"value", "label"}, its
    value already in the narration's units."""
    st, plan = statement_of(str(card.get("value") or ""), str(card.get("label") or "")), beat_cues.current()
    x0, _top, x1, _bottom = g.get_text_box(width, height)
    top, bottom = (v * height / 1920 for v in BLOCK)
    rise = RISE if g.STAT_ARRIVAL == "settle" else 0.0        # the number cards' one arrival setting
    room = x1 - x0
    lines, f_line = set_line(st, room)
    rows, tall, cap = set_statement(st, room)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    step = f_line.size * 1.22
    first = tall + LINE_AIR + cap_height(f_line)
    total = first + step * (len(lines) - 1) + f_line.size * 0.24 if lines else tall

    # the block, moved to where the photograph is calmest under it
    bare = _photo(photo, width, height)
    ends = [max(probe.textbbox((p.x, 0), p.text, font=p.font, anchor="ls")[2] for p in r) for r in rows]
    ends += [probe.textlength(t, font=f_line) for t in lines]
    last_y = max(top, bottom - total)
    places = [top + k * BLOCK_STEP for k in range(int((last_y - top) // BLOCK_STEP) + 1)] + [last_y]
    at, unrest = calmest(bare, [(x0, y, x0 + max(ends), y + total) for y in places])
    y0 = round(places[at])
    log.info("Number: %r, digits %.0f px high, set at y %d (unrest %s).", st.text, cap, y0, unrest)
    baselines = [r[0].y for r in rows] + [first + step * k for k in range(len(lines))]
    heights = [max(cap_height(p.font) for p in r) for r in rows] + [cap_height(f_line)] * len(lines)
    boxes = [(x0, y0 + y - h, x0 + end, y0 + y) for y, h, end in zip(baselines, heights, ends, strict=True)]
    shade = soft_shade((width, height), boxes, unrest[at])
    seconds, n = g.clip_seconds(), g.clip_frames()
    end = np.asarray(g._card_ground(bare, push_in((n - 1) / VIDEO_FPS, seconds)), np.float32)
    bright = Image.fromarray(end.astype(np.uint8))
    words = [(p.kind, plan_text(bright, (x0 + p.x, y0 + p.y), p.text, p.font, p.fill, "ls", target=0.0))
             for r in rows for p in r]
    under = [plan_text(bright, (x0 - probe.textbbox((0, 0), t, font=f_line, anchor="ls")[0], y0 + first + step * k), t,
                       f_line, brand.BONE, "ls", target=0.0) for k, t in enumerate(lines)]
    depth, ground, low = light_for(end, shade, [pl for _k, pl in words] + under)
    log.info("Number: the photograph darkened %.2f behind the words (least contrast %.2f).", depth, low)

    # the figure is in on its word; its unit and the phrase follow it by a few frames
    begin = plan.starts[0] if plan is not None else 0.2
    spans = {"figure": (begin, begin + beat_cues.NUMBER_IN_S)}
    spans |= {kind: (begin + after, begin + after + beat_cues.NUMBER_IN_S)
              for kind, after in (("unit", UNIT_AFTER), ("label", LINE_AFTER))}
    spans |= {"word": spans["figure"], "small": spans["figure"]}
    moving = [*words, *(("label", pl) for pl in under)]
    last: list[Image.Image] = []

    def draw(i: int) -> Image.Image:
        t = i / VIDEO_FPS
        im = g._card_ground(bare, push_in(t, seconds))          # the slow push, to the last frame
        come = {kind: g._ease((t - a) / (b - a)) for kind, (a, b) in spans.items()}
        if come["figure"] <= 0:
            return im
        if depth > 0:
            im = darkened(np.asarray(im, np.float32), shade, depth * come["figure"])
        return g.draw_set(im, [(pl, come[k], Move(dy=rise * (1 - come[k]))) for k, pl in moving if come[k] > 0])

    def joined() -> list[tuple[str, Any]]:      # as the gate reads them (record_contrast)
        return [("figure", g._JoinedPlate([pl for _k, pl in words], ground, st.text)), *(("label", p) for p in under)]

    def darker(to: float) -> float:
        nonlocal depth, ground
        if to != depth:
            depth, ground = to, read_at(end, shade, [pl for _k, pl in words] + under, to, HALO_MOST)[0]
        return least_as_graded(out, draw(n - 1), joined())
    planned = depth
    if held_on_the_graded_frame(depth, darker) != planned:
        log.info("Number: darkened from %.2f to %.2f, so its words hold on the graded frame.", planned, depth)

    def frames():
        for i in g.frame_numbers(n):
            im = draw(i)
            if i == n - 1:
                last.append(im.copy())
            yield im
    made = g._encode(frames(), out, n, width=width, height=height)
    if made and last:
        read = joined()
        g.record_contrast(out, last[0], read)
        g.record_layout(out, {"kind": "number", "digits_px": cap, "line_px": f_line.size if lines else None,
                              "top": y0, "foot": round(y0 + total), "unrest": unrest, "shade": round(depth, 2),
                              "statement": st.text, "line": st.line, "rows": [[p.text for p in r] for r in rows]})
        whole = (spans["figure"][0], spans["unit" if st.unit else "figure"][1])
        graphic_timing.write(out, "numbers", [
            graphic_timing.item(nm, p.text, *(spans["label"] if nm == "label" else whole)) for nm, p in read])
    return cast("Path | None", made)
