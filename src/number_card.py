"""
src/number_card.py
==================
The Reel's number (rc92, graphics redesign release D): one figure, said as the voice says it, and one plain line.

The statement is one line of type: its hedge in the text face, the figure and its unit in gold on the same baseline
("Nearly 1,090 to 1,168 tonnes"), as large as the column holds, broken before its unit or at its "to" only where that
makes the figure larger. Under it one line in sentence case, never under LINE_PX[1]. A second hedge of the same kind is
not said again ("Approx. 7,000", "Estimated human remains"); an estimate beside a bound goes to the line ("Up to 80%",
"..., estimated").

The photograph is the ground from the first frame. Behind the words alone it darkens, softly and only as far as they
need to be read (none on a dark, calm photograph), over the figure's own entrance, so no panel is ever seen. The words
stand where the photograph is calmest (calm_place). A count of people may stand under the line as figures of people,
each a whole number of them, its key beside it (PEOPLE).

The documentary's 16:9 card stays with graphics.render_stat_cards.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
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
from .typography import TextFitError, cap_height, fit_text, get_font, plan_text

log = logging.getLogger(__name__)

FIGURE_PX = (330, 96)      # px: the figure at the most, and at the least before the card is refused
WORD_PX = (74, 48)         # px: the hedge and a span's "to", FIGURE_WORD of the figure between these
FIGURE_WORD = 0.26
UNIT_SHARE, UNIT_MIN = 0.42, 62
LINE_PX = (56, 44)         # px: the plain line, at the most and at the least (12 px on a phone held at 270)
LINE_ROWS = 2
WORD_GAP = 0.09            # of the figure's size, between two pieces of a row
STATEMENT_MOST = 470       # px: the statement's height at the most
ROW_COST = 0.72            # one row is one statement: a further row only for a figure a good deal larger
PLACE = 4.8                # the contrast the words are planned for (the gate's 4.5 is read on the encoded frame)
HALO_MOST = 0.16           # the letters' own shadow (the system's cap): the ground is darkened before a glow is drawn
SHADE_STEP, SHADE_MOST = 0.04, 0.90
SHADE_REACH = 40           # px the darkening is full past the words
SHADE_SOFT = 300           # px: how softly it falls away
SHADE_REST = 0.40          # of the darkening, taken by the whole photograph
RISE = 14.0
# people only: a figure for so many of them, exactly (7,000 people: 70 figures of 100), its key under them
PEOPLE = re.compile(r"\b(?:people|persons|individuals|workers|soldiers|prisoners|victims|civilians|inhabitants|"
                    r"residents|pilgrims|bodies|human remains)\b", re.IGNORECASE)
PEOPLE_MARKS = (20, 100)   # figures drawn: enough to be a crowd, few enough to be one mark each
PEOPLE_ROW = 14
PEOPLE_SIZE = (47, 70)     # px: a figure's place, across and down
PEOPLE_IN_S = 1.1          # s: they come in, row by row, after the figure has landed

_ESTIMATE = {"est", "estimated", "approx", "approximately", "about", "around", "roughly", "some", "circa", "an", "c"}
_BOUND = {">": "Over", "<": "Under", "over": "Over", "more than": "More than", "under": "Under",
          "less than": "Less than"}
_UNIT = {"yrs": "years", "yr": "year", "t": "tonnes", "lb": "pounds", "lbs": "pounds", "hrs": "hours"}
_VALUE = re.compile(r"^\s*(?P<pre>[^\d]*?)\s*(?P<lo>\d[\d,.]*(?:st|nd|rd|th)?\+?)"
                    r"(?:\s*(?:[-\u2013]|\bto\b)\s*(?P<mid>(?:nearly|almost|about|over)\s+)?"
                    r"(?P<hi>\d[\d,.]*(?:st|nd|rd|th)?\+?))?"
                    r"\s*(?P<unit>.*?)\s*$", re.IGNORECASE)
_BY_ONE = re.compile(r"[,(]?\s*\bby (?:one|1) estimate\b\)?", re.IGNORECASE)
_EST = re.compile(r"\(\s*est(?:imated|\.)?\s*\)", re.IGNORECASE)
LONG_HEDGE = 9             # letters: a longer hedge ("As early as") may stand on its own row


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


def _hedge(words: str) -> tuple[str, bool]:
    """(the hedge as drawn, whether an estimate was said beside a bound): "Est. over" -> ("Over", True)."""
    low = " ".join(words.lower().replace(">", " > ").replace("<", " < ").split())
    said = [w for w in re.split(r"[\s.]+", low) if w]
    estimate = any(w in _ESTIMATE for w in said)
    rest = " ".join(w for w in said if w not in _ESTIMATE)
    if not rest:
        return ("About" if estimate else ""), False
    return _BOUND.get(rest, rest[:1].upper() + rest[1:]), estimate


def statement_of(value: str, label: str) -> Statement:
    """The words of a card (its value as the narration's units give it, and its label), each thing said once."""
    by_one = bool(_BY_ONE.search(value) or _BY_ONE.search(label))
    est = bool(_EST.search(value))
    value = re.sub(r"\([^)]*\)", " ", _BY_ONE.sub(" ", value))        # a bracketed conversion is a second figure
    m = _VALUE.match(value)
    if m:
        hedge, beside = _hedge(m["pre"])
        lo, hi, unit = m["lo"].rstrip(".,"), (m["hi"] or "").rstrip(".,"), m["unit"]
        to = f"to {m['mid'].strip().lower()}" if m["mid"] else "to" if hi else ""
    else:                                  # a quantity in words: "Thousands", "Some two millennia"
        words = value.split()
        k = 0
        while k < len(words) - 1 and words[k].lower().rstrip(".") in _ESTIMATE | set(_BOUND):
            k += 1
        hedge, beside = _hedge(" ".join(words[:k]))
        lo, to, hi, unit = " ".join(words[k:]), "", "", ""
    if est and not hedge:
        hedge = "About"
    beside = beside or est
    unit = " ".join(_UNIT.get(w.lower().rstrip("."), w) for w in unit.split())
    line = " ".join(_BY_ONE.sub(" ", label).split()).strip(" ,")
    if hedge:
        line = re.sub(r"^(?:est\.?|estimated)\s+", "", line, flags=re.IGNORECASE)
    if hedge != "About" and (beside or by_one) and not re.search(r"\bestimated?\b", line, re.IGNORECASE):
        line += ", by one estimate" if by_one else ", estimated"
    return Statement(hedge, lo.upper(), to, hi.upper(), unit.upper(), line[:1].upper() + line[1:])


_TAIL = re.compile(r",|\s(?:containing|with|within|in|on|at|from|during|for|across|among|inside|near|before|after)\s",
                   re.IGNORECASE)


def shortened(st: Statement) -> Statement | None:
    """The statement with its line cut at its first later phrase ("Openwork stupas on the terraces" -> "Openwork
    stupas"), what makes it an estimate kept; None where there is nothing to cut."""
    said = re.search(r", (?:estimated|by one estimate)$", st.line)
    body = st.line[:said.start()] if said else st.line
    m = _TAIL.search(body)
    if m is None or not m.start():
        return None
    return replace(st, line=body[:m.start()] + (said.group() if said else ""))


def people_of(st: Statement) -> tuple[int, int] | None:
    """(figures, how many people each stands for) for a single count of people, exact with nothing left over; else
    None. The most figures up to PEOPLE_MARKS, each a power of ten."""
    if st.hi or not PEOPLE.search(f"{st.unit} {st.line}") or not re.fullmatch(r"\d[\d,]*", st.lo):
        return None
    count = int(st.lo.replace(",", ""))
    for each in (1, 10, 100, 1000, 10_000):
        if count % each == 0 and PEOPLE_MARKS[0] <= count // each <= PEOPLE_MARKS[1]:
            return count // each, each
    return None


def people_mask(count: int) -> Image.Image:
    """`count` figures of a person in rows of PEOPLE_ROW, the last row short where they do not fill it (L)."""
    w, h, ss = PEOPLE_SIZE[0], PEOPLE_SIZE[1], 4
    one = Image.new("L", (w * ss, h * ss), 0)
    d = ImageDraw.Draw(one)
    cx, u = w * ss / 2, 0.88 * h * ss
    d.ellipse([cx - 0.115 * u, 0.02 * u, cx + 0.115 * u, 0.25 * u], fill=255)
    d.rounded_rectangle([cx - 0.18 * u, 0.29 * u, cx + 0.18 * u, 0.62 * u], 0.09 * u, fill=255)
    for side in (-1, 1):
        a, b = sorted((cx + side * 0.02 * u, cx + side * 0.13 * u))
        d.rounded_rectangle([a, 0.50 * u, b, 0.92 * u], 0.04 * u, fill=255)
    one = one.resize((w, h), Image.Resampling.LANCZOS)
    sheet = Image.new("L", (w * PEOPLE_ROW, h * -(-count // PEOPLE_ROW)), 0)
    for k in range(count):
        sheet.paste(one, (w * (k % PEOPLE_ROW), h * (k // PEOPLE_ROW)))
    return sheet


@dataclass(frozen=True)
class Piece:
    text: str
    font: Any
    fill: tuple[int, int, int]
    x: float
    y: float


def _bone() -> tuple[int, int, int]:
    return cast("tuple[int, int, int]", brand.BONE)


def _faces(px: float, unit_px: float) -> tuple[Any, Any, Any]:
    word = round(max(WORD_PX[1], min(WORD_PX[0], px * FIGURE_WORD)))
    return g.figure_font(px), get_font(brand.TEXT_FONT, word, weight=700, role="label"), g.figure_font(unit_px)


def _rows(st: Statement) -> list[list[list[tuple[str, str]]]]:
    """The ways to break the statement into rows, each row its (kind, words): whole, before its unit, at its "to"."""
    head = [("word", st.hedge)] if st.hedge else []
    unit = [("unit", st.unit)] if st.unit else []
    far = [("word", st.to), ("figure", st.hi)] if st.hi else []
    near = [("figure", st.lo)]
    ways = [[head + near + far + unit]]
    if unit:
        ways.append([head + near + far, unit])
    if far:
        ways.append([head + near, far + unit])
        if unit:
            ways.append([head + near, far, unit])
    if head and not far and (len(st.hedge) > LONG_HEDGE or not st.lo[:1].isdigit()):
        ways.append([head, near + unit])
    return ways


def set_statement(st: Statement, room: float) -> tuple[list[list[Piece]], float, float]:
    """(the rows' pieces from x 0 and the first row's cap top at 0, the height, the figure's px): the way and the size
    that make the figure largest, a further row only where it is worth ROW_COST."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    best: tuple[float, list[list[Piece]], float, float] | None = None
    for way in _rows(st):
        for px in range(FIGURE_PX[0], FIGURE_PX[1] - 1, -6):
            alone = way[-1][0][0] == "unit"
            unit_px = max(UNIT_MIN, px * (0.62 if alone else UNIT_SHARE))
            figure, word, unit = _faces(px, unit_px)
            rows, y, wide = [], 0.0, 0.0
            for k, row in enumerate(way):
                kinds = {kind for kind, _t in row}
                cap = cap_height(figure if "figure" in kinds else unit if "unit" in kinds else word)
                y += cap + (0 if k == 0 else max(26.0, 0.17 * cap_height(figure)))
                x, pieces = 0.0, []
                for j, (kind, text) in enumerate(row):
                    font = {"figure": figure, "word": word, "unit": unit}[kind]
                    x0, _t, x1, _b = probe.textbbox((0, 0), text, font=font, anchor="ls")
                    if j:
                        x += 6 if text.startswith("%") else max(16.0, px * WORD_GAP)
                    pieces.append(Piece(text, font, _bone() if kind == "word" else g.figure_fill(), x - x0, y))
                    x += x1 - x0
                wide = max(wide, x)
                rows.append(pieces)
            if len(way) > 1 and all(r[0][0] == "word" and r[1][0] == "figure" for r in way[:2] if len(r) > 1) \
                    and min(len(r) for r in way[:2]) > 1:       # "Nearly 1,090 / to 1,168": the numbers share an edge
                edge = max(r[1].x for r in rows[:2])
                for k, pieces in enumerate(rows[:2]):
                    by = edge - pieces[1].x
                    rows[k] = [replace(p, x=p.x + by) for p in pieces]
                    wide = max(wide, *(probe.textbbox((p.x, 0), p.text, font=p.font, anchor="ls")[2] for p in rows[k]))
                rows[0][0] = replace(rows[0][0], x=0.0)
            if wide <= room and y <= STATEMENT_MOST:
                score = px * ROW_COST ** (len(way) - 1)
                if best is None or score > best[0]:
                    best = (score, rows, y, float(px))
                break
    if best is None:
        raise TextFitError(st.text, [st.text], figure, room, 3)
    return best[1], best[2], best[3]


def soft_shade(size: tuple[int, int], boxes: Sequence[Sequence[float]]) -> Any:
    """How much of the darkening each pixel takes: 1 on every word, falling away over half the frame to SHADE_REST,
    which the whole photograph takes. Light falling off a scene: it has no edge, no corner and no flat top to see."""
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
    return np.clip(SHADE_REST + (1 - SHADE_REST) * a, 0.0, 1.06)[..., None]


def darkened(photo: Any, shade: Any, depth: float) -> Image.Image:
    """The photograph with its light taken down (never a tint laid over it: its hues stay its own)."""
    return Image.fromarray((photo * np.clip(1 - shade * depth, 0.0, 1.0) + 0.5).astype(np.uint8))


def light_for(end: Any, shade: Any, plates: Sequence[Any]) -> tuple[float, Image.Image, float]:
    """(how far the photograph's light is taken down, the ground so darkened, the words' least contrast on it): the
    least at which every word reads with a slight shadow of its own, none where the photograph is dark; the plates are
    left solved on that ground."""
    def read_on(depth: float, halo: float) -> tuple[Image.Image, float]:
        ground = darkened(end, shade, depth)
        return ground, min(float(p.solve(ground, PLACE, max_halo=halo).contrast or 0.0) for p in plates)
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
    if plan is not None and plan.brief:
        st = shortened(st) or st
    x0, top, x1, bottom = g.get_text_box(width, height)
    room = x1 - x0
    rows, tall, px = set_statement(st, room)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    lines, f_line, _ = fit_text(probe, st.line or " ", cast(str, brand.TEXT_FONT), LINE_PX[0], room, LINE_ROWS,
                                LINE_PX[1], weight=700, quiet=True, role="label")
    step = f_line.size * 1.24 if lines else 0.0
    first = tall + (cap_height(f_line) + max(42.0, 0.26 * cap_height(rows[0][-1].font)) if lines else 0.0)
    total = first + step * (len(lines) - 1) + (f_line.size * 0.24 if lines else 0.0)

    start = plan.starts[0] if plan is not None else 0.2
    begin, land = g.entrance_span(start, g.FIGURE_SETTLE)
    crowd, key = people_of(st), ""
    if crowd and lines:
        key = f"1 figure = {crowd[1]:,} people" if crowd[1] > 1 else "1 figure = 1 person"
        mask = people_mask(crowd[0])
        more = mask.height + 30 + f_line.size * 1.5
        said = graphic_timing.record("numbers", [graphic_timing.item("", f"{st.text} {st.line}", begin, land),
                                                 graphic_timing.item("", key, land, land + 0.3)])
        if total + more > bottom - top or graphic_timing.reading_end(said) > g.clip_seconds():
            crowd, key = None, ""
        else:
            total += more

    bare = _photo(photo, width, height)
    wide = max(probe.textbbox((p.x, 0), p.text, font=p.font, anchor="ls")[2] for r in rows for p in r)
    wide = max([wide, *(probe.textlength(t, font=f_line) for t in lines)])
    places = [max(top, (top + bottom - total) / 2), float(top), max(float(top), bottom - total)]
    at, unrest = calmest(bare, [(x0, y, x0 + wide, y + total) for y in places])
    y0 = round(places[at])
    log.info("Number: %r at %.0f px, set at y %d (%s, unrest %s).", st.text, px, y0,
             ("middle", "top", "foot")[at], unrest)

    boxes = [(x0, y0 + r[0].y - cap_height(r[0].font), x0 + probe.textbbox((r[-1].x, 0), r[-1].text, font=r[-1].font,
                                                                            anchor="ls")[2], y0 + r[0].y) for r in rows]
    line_y = [y0 + first + step * k for k in range(len(lines))]
    boxes += [(x0, y - cap_height(f_line), x0 + probe.textlength(t, font=f_line), y)
              for t, y in zip(lines, line_y, strict=True)]
    if key:
        crowd_at = (x0, round(y0 + first + step * (len(lines) - 1) + 34))
        key_y = crowd_at[1] + mask.height + f_line.size * 1.1
        boxes += [(x0, crowd_at[1], x0 + mask.width, crowd_at[1] + mask.height),
                  (x0, key_y - cap_height(f_line), x0 + probe.textlength(key, font=f_line), key_y)]
    shade = soft_shade((width, height), boxes)
    seconds, n = g.clip_seconds(), g.clip_frames()
    end = np.asarray(g._card_ground(bare, push_in((n - 1) / VIDEO_FPS, seconds)), np.float32)

    bright = Image.fromarray(end.astype(np.uint8))
    figure = [plan_text(bright, (x0 + p.x, y0 + p.y), p.text, p.font, p.fill, "ls", target=0.0)
              for r in rows for p in r]
    under = [plan_text(bright, (x0 - probe.textbbox((0, 0), t, font=f_line, anchor="ls")[0], y0 + first + step * k), t,
                       f_line, brand.BONE, "ls", target=0.0) for k, t in enumerate(lines)]
    keyed = [plan_text(bright, (x0, key_y), key, f_line, brand.BONE, "ls", target=0.0)] if key else []

    depth, ground, low = light_for(end, shade, figure + under + keyed)
    log.info("Number: the photograph darkened %.2f behind the words (least contrast %.2f).", depth, low)

    if key:       # each figure's turn: along its row, the rows a little behind one another
        yy, xx = np.mgrid[0:mask.height, 0:mask.width]
        turn = (yy // PEOPLE_SIZE[1]) * PEOPLE_ROW + xx // PEOPLE_SIZE[0]
        people_order = turn / max(1, crowd[0] if crowd else 1)
    last: list[Image.Image] = []

    def draw(i: int) -> Image.Image:
        t = i / VIDEO_FPS
        im = g._card_ground(bare, push_in(t, seconds))          # the slow push, to the last frame
        a = g._ease((t - begin) / (land - begin))
        if a <= 0:
            return im
        if depth > 0:
            im = darkened(np.asarray(im, np.float32), shade, depth * a)
        if key and t > land:
            come = np.clip((t - land) / PEOPLE_IN_S * 1.15 - people_order, 0.0, 0.15) / 0.15
            im.paste(g.figure_fill(), crowd_at, Image.fromarray((np.asarray(mask, np.float32) * come).astype(np.uint8)))
        words = [(p, a, Move(dy=RISE * (1 - a))) for p in figure + under]
        return g.draw_set(im, words + [(p, g._ease((t - land) / 0.3), Move()) for p in keyed])

    def frames():
        for i in g.frame_numbers(n):
            im = draw(i)
            if i == n - 1:
                last.append(im.copy())
            yield im
    made = g._encode(frames(), out, n, width=width, height=height)
    if made and last:
        joined = [("figure", g._JoinedPlate(figure, ground, st.text)), *(("label", p) for p in under),
                  *(("key", p) for p in keyed)]
        g.record_contrast(out, last[0], joined)
        g.record_layout(out, {"kind": "number", "figure_px": px, "line_px": f_line.size if lines else None,
                              "place": ("middle", "top", "foot")[at], "unrest": unrest, "shade": round(depth, 2),
                              "statement": st.text, "line": st.line, "rows": [[p.text for p in r] for r in rows],
                              "people": {"figures": crowd[0], "each": crowd[1]} if key and crowd else None})
        graphic_timing.write(out, "numbers", [graphic_timing.item(name, p.text, *((land, land + 0.3) if name == "key"
                                                                                      else (begin, land)))
                                              for name, p in joined])
    return cast("Path | None", made)
