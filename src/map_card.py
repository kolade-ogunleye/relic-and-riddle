"""
src/map_card.py
===============
The Reel's locator map (rc92, graphics redesign release B): where it is, read in one look.

The place's name large, one line that says where that is, the country lit and toned so that the pin leads, at most one
sea named, and nothing else: no neighbours' names, no globe, no name of the country on its own ground. The view opens on
the continent with the site marked and flies in on it in one move; the pin drops as it lands, the name with it; then
it drifts to its last frame. How long the flight takes is the beat's to say (beat_cues.map_clock).

The ground is the product's own (graphics.relief_base): its relief, borders and lakes, and its neutral ground with
dashed edges where Natural Earth records a claim (map_layers). On that ground no country is lit and no country is
named, whoever the topic names (geo.site_home). What a place is decides whether there is a map (geo.place_kind):

  point    a site or its city: the pin
  area     a region: its sourced extent, cut to the land, where the place carries one ("extent"); else the pin on the
           region's own point, said to be approximate
  unknown  no map

The documentary's 16:9 map and the carousel's map slide stay with graphics.render_locator.
"""
from __future__ import annotations

import itertools
import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import beat_cues, brand, geo, graphic_timing
from . import graphics as g
from .brand_system import role_sizes, tok
from .config import VIDEO_FPS
from .moving_text import Mask, Move, lay, mix
from .safe_zones import caption_band_top
from .typography import TextPlate, cap_height, fit_text, get_font, plan_text

log = logging.getLogger(__name__)

OPEN_SPAN = 60.0        # degrees across the first frame: the continent the place is on
OPENS = (1.7, 6.0)      # times the resting view that is, at the least (a move the eye sees) and at the most
OPEN_AT = (0.5, 0.42)   # of the frame: where the site stands on the first, its continent round it
FLIGHT_RATE = 1.4       # and no more than e to this a second of the flight: a move the eye can follow
STREAK_PX = 2.0         # px between two copies of a line as the shutter sees the flight
OPEN_MOST = 90.0        # degrees: and never so wide that the frame's height runs round the globe
DRIFT_RATE = 0.035      # of the view a second: a push the eye can see, to the last frame
BASE_PER_PX = 1.18      # base px per frame px at rest (the push samples past 1:1)
PIN_K = 1.3             # the pin against the locator's
PIN_DROP = (40, 0.18, 0.6)      # px over the site it starts, s it falls, and its size then: it is never over other land
LANDING_RING = (0.9, 40, 230, 8.0, 1.0)         # s; px across from, to; its line; how strong: as the pin touches down
CALM_RING = (1.4, 40, 170, 5.0, 0.7)            # and the softer one that follows while the map stands,
RING_EVERY_S = 1.6      # one each so many seconds, none the beat would cut off
RING_CASE = 3.0         # px of INK each side of the landing ring's line: what shows it on the gold land
RING_AIR = 10           # px a ring's edge keeps from words on the open sea and from the captions
STACKED = 2             # sizes tried of a name of several words set on two rows, where it is narrower beside a coast
WORDS_DROP = 14         # px the words come down as they land with the pin
HOME_LIT = 0.50         # the lit country's fill, this far from the map's own tone to the brand's gold
SMALL_RING = 24         # px: a ring of border smaller than this is not drawn (Baikonur's lease: a stray circle)
TITLE_ROWS = 2          # of the name; the line under it has one (operator, 2026-12-25)
BLOCK_AIR = 14          # px round the words that are the same ground as under them
SKETCH = 0.5            # of the frame's size: the map of whose ground is whose, to judge the words' places on it
SEA, HOME, OTHER = 0, 1, 2      # whose ground a point of the map is: no land, the lit country, any other
PLATE_ON = {HOME: 10.0, OTHER: 120.0}            # what the plate costs the picture, whole on the one or the other
BESIDE = 150            # px between the words and the pin, at the most: name and pin are one thing to read
FORM_PRICE, SIZE_PRICE = 15.0, 16.0      # a shorter line under the name; the name at half its largest size costs half
PLATE_ROOM, PLATE_ROWS = 640, 2         # px across the plate's words at the most, and the name's rows; the line has one
PLATE_NAME = 42         # px: the name on the plate at the most: the plate covers little of the ground
PLATE_LINES = ((33, 32), (30, 28))      # px: the line on the plate; the second where no form of it fits
PLATE_PAD, PLATE_AIR = 17, 10           # px: the plate's margin round its words, and from it to the pin
PLATE_HELD = 0.96       # its INK: crisp and dark, the country hardly seen through it
TITLE_LEAST = 84        # px: smaller type than this is not tried for a calmer place
SEA_OFF = 70            # px more than its own air the sea's name keeps over and under the words: no line of theirs
# regions wider than the country the line goes on to name: "Levant, Syria" places nothing
WIDER_LANDS = frozenset(("levant", "the levant", "middle east", "near east", "mesopotamia", "balkans", "the balkans",
                         "scandinavia", "caucasus", "the caucasus", "maghreb", "sahel", "central asia"))
SEA_PLATE = 14          # px between the plate's edge and a sea's name
# other framings of the country, as a share of its own, and what each costs the picture
FRAMINGS = ((1.0, 0.0), (0.91, 3.0), (1.1, 3.0), (1.2, 6.0), (0.82, 7.0), (1.32, 9.0), (1.45, 12.0), (0.68, 13.0),
            (1.6, 16.0), (0.56, 19.0))
TITLE_STEP = (42, 27)   # px between two places tried for the words, across and down
LINE_PX = (84, 52)      # px: the line under the name, at the most and at the least
LINE_SHARE = 0.62       # and of the name's own size at the most: the name leads
NEIGHBOURS = 2          # at most this many neighbours named, small, where their ground has room
AIR = 34                # px between the words and the pin
PIN_ASIDE = 0.18        # of the frame's width: the most the pin stands off its middle
WHOLE = 0.90            # of the country in view, where a view of WHOLE_MOST degrees or less holds it
COUNTRY_AT = 0.40       # of the frame's height: a country whole in view has its middle here, over the captions
EDGE = 0.03             # of the frame's width between a country whole in view and the frame's edge, to the last frame
MAIN = 0.92             # of the country's ground: its largest parts up to this are what has to be in view
WHOLE_MOST = 30.0
COUNTRY_MOST = 62.0      # the same where the country itself is the place
WHOLE_OPENS = 3.2       # times the locator's own framing, at the most; but a country this many degrees across, whole:
SMALL_COUNTRY = 7.0
TINY_HOME = 0.05        # of the frame: a country smaller than this says nothing by its shape
SHAPE = 0.20            # of the frame lit: a view with less opens until a coast people know is in it
TINY_OPENS, TINY_MOST = 11.0, 50.0   # degrees: such a view opens to the first, and on until land and sea both show
LAND_TELLS = (0.05, 0.93)            # the share of land between which a view has a shape to know
NEUTRAL_NEAR = 2.0      # degrees of arc: contested ground this near the site is the site's
NEAR = 40.0             # degrees of arc: the country's ground further from the site is not framed for


@dataclass(frozen=True)
class Title:
    """The words and where they stand: the name's rows, the line under it, each (text, (x, baseline)), and their box."""
    rows: tuple[tuple[str, tuple[float, float]], ...]
    font: Any
    line: tuple[tuple[str, tuple[float, float]], ...]
    line_font: Any
    anchor: str
    box: tuple[float, float, float, float]

    def moved(self, dx: float, dy: float) -> Title:
        """The same words elsewhere."""
        rows, line = (tuple((t, (x + dx, y + dy)) for t, (x, y) in of) for of in (self.rows, self.line))
        x0, y0, x1, y1 = self.box
        return Title(rows, self.font, line, self.line_font, self.anchor, (x0 + dx, y0 + dy, x1 + dx, y1 + dy))


@dataclass(frozen=True)
class View:
    """One layout tried: the words' place and the pin's point on the frame."""
    name: str
    title: Title
    pin: tuple[float, float]


def place_lines(place: Mapping[str, Any], home: Any, contested: bool) -> tuple[str, str]:
    """(the name, the line under it). The line: the city the site stands in (else the region) and the country, each once
    and never the name again; a region's own point says it is approximate. On contested ground no country is named: a
    part that is any country's name is left out. A country is the topic's wording where the ground agrees with it, else
    the ground's own."""
    place = g.unclaimed(place) if contested else place
    name = " ".join(str(place.get("label") or "").split())
    city, area = (" ".join(str(place.get(key) or "").split()) for key in ("city", "region"))
    if city and geo.fold(city) not in geo.fold(name):       # Rome says more than Lazio
        area = city
    said = " ".join(str(place.get("country") or "").split())
    country = ""
    if home is not None:
        country = said if said and geo._hint_matches(home, said) else str(home.get("full_name") or home.get("display"))
    if geo.place_kind(place) == "area" and not place.get("extent"):
        area = "Approximate location"
    parts = [p.strip() for p in area.split(",") if geo.fold(p.strip()).casefold() not in WIDER_LANDS]
    # "Upper Egypt, Egypt" and "Alexandria / Alexandria Governorate" say a name twice
    parts = [p for p in parts if not country or not (geo.fold(p).endswith(" " + geo.fold(country))
                                                     or geo.fold(p).startswith(geo.fold(name) + " "))]
    parts = [p for p in [*parts, country] if p and geo.fold(p) != geo.fold(name)]
    kept: list[str] = []
    for p in parts:
        if not any(geo.fold(p) == geo.fold(q) for q in kept):
            kept.append(p)
    if not kept and home is None and not contested and said:         # on the open sea, which is no country's
        kept.append(f"Off {said}")
    return name, ", ".join(kept)


def set_title(name: str, line: str, width: int, height: int, smaller: int = 0) -> tuple[list[str], Any, list[str], Any]:
    """The name in the display face at the largest token its rows allow (`smaller`: that many tries further
    down), and the line under it."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    x0, _y0, x1, _y1 = g.get_text_box(width, height)
    room = x1 - x0
    text = name.upper().replace("'", "\u2019")
    canvas = "tall"
    tries = [(text, "display_xl", px, 1) for px in role_sizes("display_xl", canvas, width)]
    # a name too long for a row breaks at its spaces, then after its hyphens (Port-aux-Francais)
    tries += [(form, "display_m", px, rows) for form in dict.fromkeys((text, text.replace("-", "- ")))
              for rows in range(1, TITLE_ROWS + 1) for px in role_sizes("display_m", canvas, width)]
    lines: list[str] = []
    font: Any = None
    for form, role, px, rows in tries[smaller:]:
        size = round(px)
        try:
            lines, font, _ = fit_text(probe, form, cast(str, brand.DISPLAY_FONT), size, room, rows, size, quiet=True,
                                      role=role)
        except g.TextFitError:
            continue
        lines = [ln.replace("- ", "-") for ln in lines]
        break
    else:            # one word wider than the frame at the display face's least size: the place labels' own face
        faces = map(g.place_font, g.site_steps(width, height))
        font = next((f for f in faces if probe.textlength(text, font=f) <= room), None)
        if font is None:
            raise g.refuse_map("map_title_refused", f"the name {name!r} does not fit the frame at any size")
        lines = [text]
    if not line:
        return lines, font, [], None
    under = line_under(line, font, room)
    if under is None:
        raise g.refuse_map("map_title_refused", f"the line {line!r} does not fit under the name")
    return lines, font, [line], under[1]


def line_under(line: str, font: Any, room: float) -> tuple[str, Any] | None:
    """The line under a name in `font` and its face, at the largest size `room` px hold; None: at none."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    most = max(LINE_PX[1], min(LINE_PX[0], round(font.size * LINE_SHARE)))
    faces = (g.place_font(px) for px in range(most, LINE_PX[1] - 1, -2))
    return next(((line, face) for face in faces if probe.textlength(line, font=face) <= room), None)


def line_forms(line: str) -> list[str]:
    """The line under the name, whole, then with one half of an "A / B" (its later, present name first), then the
    country alone: the first that fits is drawn."""
    parts = line.split(", ")
    halves = [[p.split(" / ")[k].strip() if " / " in p else p for p in parts] for k in (-1, 0)]
    return list(dict.fromkeys([line, *(", ".join(dict.fromkeys(h)) for h in halves if " / " in line), parts[-1]]))


def said_line(line: str, said: Mapping[str, str]) -> str:
    """The line under the name as much as its beat has time for (beat_cues.map_plan): full, its country, or none."""
    return {"country": line_forms(line)[-1], "none": ""}.get(said.get("line", ""), line)


def plate_words(name: str, line: str, width: int, height: int) -> list[tuple[list[str], Any, list[str], Any]]:
    """The words as the map's plate may hold them, wide rather than tall: the name in the places' own face, at its
    largest step, on one row or on two (PLATE_ROWS), and under it, on one row, the first form of the line that fits."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    room = PLATE_ROOM * width / 1080
    upper = name.upper().replace("'", "\u2019")
    words = upper.split()
    halves = [[" ".join(words[:k]), " ".join(words[k:])] for k in range(1, len(words))][:len(words) * (PLATE_ROWS > 1)]
    under = next(((form, face) for sizes in PLATE_LINES for form in line_forms(line) for size in sizes
                  for face in (g.place_font(round(size * width / 1080)),)
                  if probe.textlength(form, font=face) <= room), None) if line else ("", None)
    for px in g.site_steps(width, height):
        if px > PLATE_NAME * width / 1080 or under is None:
            continue
        face = g.place_font(px)

        def across(rows: list[str], face: Any = face) -> float:
            return max(probe.textlength(row, font=face) for row in rows)
        fit = [rows for rows in ([upper], *sorted(halves, key=across)[:1]) if across(rows) <= room]
        if fit:
            return [(rows, face, [under[0]] if line else [], under[1]) for rows in fit]
    return []


def title_sizes(name: str, line: str, width: int, height: int) -> list[tuple[list[str], Any, list[str], Any]]:
    """The words at the largest type that holds them, then at up to two smaller settings (another size or another
    break) for a view with no place for the largest."""
    out: list[tuple[list[str], Any, list[str], Any]] = []
    for smaller in range(24):
        try:
            words = set_title(name, line, width, height, smaller)
        except g.LayoutError:
            break
        if all((words[0], words[1].size) != (w[0], w[1].size) for w in out):
            out.append(words)
        if len(out) > 1 and words[1].size < TITLE_LEAST:
            out.pop()
            break
        if len(out) == 3:
            break
    return [*out, *stacked(name, line, width, height, out)]


def stacked(name: str, line: str, width: int, height: int, tried: Sequence[tuple[list[str], Any, list[str], Any]]
            ) -> list[tuple[list[str], Any, list[str], Any]]:
    """The name on two rows of like width ("MACHU / PICCHU") in the display face, at its largest sizes, where `tried`
    sets it on one row alone: beside a coast the narrower block may stand at sea where the long row cannot."""
    words = name.upper().replace("'", "\u2019").split()
    if len(words) < 2 or not tried or any(len(w[0]) > 1 for w in tried):
        return []
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    x0, _y0, x1, _y1 = g.get_text_box(width, height)
    out: list[tuple[list[str], Any, list[str], Any]] = []
    for px in role_sizes("display_m", "tall", width):
        font = get_font(cast(str, brand.DISPLAY_FONT), round(px), role="display_m")

        def across(rows: list[str], font: Any = font) -> float:
            return max(probe.textlength(row, font=font) for row in rows)
        rows = min(([" ".join(words[:k]), " ".join(words[k:])] for k in range(1, len(words))), key=across)
        under = line_under(line, font, x1 - x0) if line else ("", None)
        if px >= TITLE_LEAST and across(rows) <= x1 - x0 and under is not None:
            out.append((rows, font, [under[0]] if line else [], under[1]))
    return out[:STACKED]


def title_at(lines: Sequence[str], font: Any, line: Sequence[str], f_line: Any, x: float, top: float, anchor: str
             ) -> Title:
    """The words with the first row's cap top at `top`, from `x` ("ls"), up to it ("rs") or about it ("ms")."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    cap = cap_height(font)
    step = max(cap * 1.26, float(font.size) * 1.10)      # the display face's spacing, for a face of low capitals too

    def flush(text: str, face: Any) -> float:
        """The x that sets the row's INK on the margin: a large letter's own side bearing set it in from the line."""
        x0, _t, x1, _b = probe.textbbox((0, 0), text, font=face, anchor=anchor)
        return x - {"ls": x0, "rs": x1, "ms": (x0 + x1) / 2}[anchor]
    rows = tuple((t, (flush(t, font), round(top + cap + step * k))) for k, t in enumerate(lines))
    foot = rows[-1][1][1]
    under = []
    for k, text in enumerate(line):
        foot = foot + cap_height(f_line) * (2.0 if k == 0 else 1.7)
        under.append((text, (flush(text, f_line), round(foot))))
    boxes = [probe.textbbox(xy, t, font=font, anchor=anchor) for t, xy in rows]
    boxes += [probe.textbbox(xy, t, font=f_line, anchor=anchor) for t, xy in under]
    return Title(rows, font, tuple(under), f_line, anchor,
                 (min(b[0] for b in boxes), top, max(b[2] for b in boxes), max(b[3] for b in boxes)))


def views(words: tuple[list[str], Any, list[str], Any], x: float, width: int, height: int,
          at: float | None = None) -> list[View]:
    """The places the words may take beside a pin at `x`: over it or under it, from the left margin to the right, clear
    of the pin and within BESIDE of it. `at`: the pin's height that holds the country in the middle of the frame."""
    x0, y0, x1, y1 = g.get_text_box(width, height)
    k = min(width, height) / 1080
    at_left, at_right = title_at(*words, x0, 0, "ls"), title_at(*words, x1, 0, "rs")
    tall = at_left.box[3]
    head, air = g.PIN_HEIGHT * PIN_K * k, AIR * k
    across, step = TITLE_STEP[0] * k, TITLE_STEP[1] * k
    wide = at_left.box[2] - at_left.box[0]
    edges = [("left", x0 + across * j, "ls") for j in range(int(max(0.0, x1 - x0 - wide) / across) + 1)]
    edges.append(("right", float(x1), "rs"))
    # the pin in what the words leave it, over them or under them: about its middle, else further from them, where the
    # view then brings other ground under the words
    ranges = []
    for lean in (0.50, 0.95, 0.30, 0.72):
        pin_y = y0 + tall + air + head + max(0.0, y1 - y0 - tall - air - head) * lean
        ranges.append((f"over {lean:.0%}", pin_y, float(y0), pin_y - head - air - tall))
    for lean in (0.62, 0.15, 0.38, 0.85):
        pin_y = y0 + head + max(0.0, y1 - y0 - tall - 2 * air - head) * lean
        ranges.append((f"under {lean:.0%}", pin_y, pin_y + 2 * air, y1 - tall))
    if at is not None and y0 + tall + air + head <= at <= y1:
        ranges.append(("over", at, float(y0), at - head - air - tall))
    if at is not None and y0 + head <= at <= y1 - tall - 2 * air:
        ranges.append(("under", at, at + 2 * air, y1 - tall))
    out = []
    for name, pin_y, lo, hi in ranges:
        for j in range(max(1, int((hi - lo) / step) + 1)):
            for side, edge, anchor in edges:
                title = at_left.moved(edge - x0, round(lo + step * j)) if anchor == "ls" else \
                    at_right.moved(0, round(lo + step * j))
                if apart(title, (x, pin_y), k) <= BESIDE * k:
                    out.append(View(f"{name}, {side} {edge:.0f}, {j}", title, (x, pin_y)))
    return out


def apart(title: Title, pin: tuple[float, float], k: float) -> float:
    """px between the words' box and the pin's own."""
    head = g.PIN_HEIGHT * PIN_K * k
    x0, y0, x1, y1 = title.box
    aside, off = max(x0 - pin[0], pin[0] - x1) - head / 3, max(y0 - pin[1], pin[1] - head - y1)
    return math.hypot(max(aside, 0.0), max(off, 0.0))


def span_for(lat: float, lon: float, home: Any, width: int, height: int, sea: bool, whole: bool = False,
             end: float = 1.0) -> tuple[float, float, float]:
    """(the resting view's degrees across, lat, lon): the locator's own framing (graphics.locator_span; an island on
    itself, graphics.island_span), the site moved onto its island where the data puts it beside it; opened up to
    WHOLE_MOST (COUNTRY_MOST where the country is the place: `whole`) where that brings the country into view, whole to
    its edges at the `end` of the move where it can be, so its shape is the one the viewer knows, else kept: a wider
    view of a part shows only more of its neighbours. A view of little but sea opens until SHAPE of it, or about the
    most there is, is the lit country, and past TINY_OPENS a country too small to show (Vatican, Tuvalu) until land and
    sea both tell where it is."""
    span = g.locator_span(lat, lon, home, width, height)
    if not sea and abs(lat) < g.POLAR_REACH:
        island = g.island_span(lat, lon, home, width, height, span)
        if island is not None:
            lat, lon = g.island_site(lat, lon, home, width, height, island)
            span = island
    most = COUNTRY_MOST if whole else max(SMALL_COUNTRY, min(WHOLE_MOST, span * WHOLE_OPENS))
    ground, own = home_near(lat, lon, home), span
    if ground is not None:
        spans = [own * 1.06 ** k for k in range(80) if own * 1.06 ** k < max(most, own * 1.01)]
        most_of_it = [s for s in spans if seen(ground, s, pin_x(ground, s, width), width, height) >= WHOLE]
        main = main_box(ground)
        all_of_it = [s for s in most_of_it if in_frame(main, s, pin_x(ground, s, width), None, end, width, height)]
        span = next(iter(all_of_it or most_of_it), spans[-1] if whole else own)

    if home is not None and (now := lit_share(lat, lon, span, home, width, height)[1]) < SHAPE:
        steps = itertools.takewhile(lambda s: s <= TINY_OPENS, (span * 1.15 ** k for k in range(1, 40)))
        shares = {s: lit_share(lat, lon, s, home, width, height)[1] for s in steps}
        most_lit = max(shares.values(), default=0.0)
        if most_lit > now * 1.3:            # a country whole in view already is no larger further out
            enough = [s for s, lit in shares.items() if lit >= min(SHAPE, most_lit * 0.9)]
            span = enough[0] if most_lit >= SHAPE else enough[-1]       # scattered islands: as much round them as holds
    if home is not None and lit_share(lat, lon, span, home, width, height)[1] < TINY_HOME:
        span = max(span, TINY_OPENS)
        while span < TINY_MOST and not (LAND_TELLS[0] <= lit_share(lat, lon, span, home, width, height)[0]
                                        <= LAND_TELLS[1]):
            span *= 1.25
    return span, lat, lon


def main_box(ground: Any) -> tuple[float, float, float, float]:
    """The box of the country's largest parts, up to MAIN of its ground: what a viewer knows its shape by."""
    parts = sorted(getattr(ground, "geoms", [ground]), key=lambda p: -p.area)
    held, kept = 0.0, []
    for part in parts:
        kept.append(part.bounds)
        held += part.area
        if held >= MAIN * ground.area:
            break
    return (min(b[0] for b in kept), min(b[1] for b in kept), max(b[2] for b in kept), max(b[3] for b in kept))


def in_frame(main: Sequence[float], span: float, x: float, y: float | None, end: float, width: int, height: int
             ) -> bool:
    """Whether the country (main_box) stands whole in the frame with EDGE round it, the view `span` degrees across and
    `end` times closer, the pin at (x, y); `y` None: at the height that suits it best."""
    px, edge = width / span * end, EDGE * width
    if x + main[0] * px < edge or x + main[2] * px > width - edge:
        return False
    if y is None:
        return (main[3] - main[1]) * px <= height - 2 * edge
    return y + main[1] * px >= edge and y + main[3] * px <= height - edge


def lit_share(lat: float, lon: float, across: float, home: Any, width: int, height: int) -> tuple[float, float]:
    """The shares of the frame that are land, and the lit country, on a view `across` degrees wide."""
    view = g.PolarProjection(lon, lat, width / 2, height * 0.4, width / across)
    land, lit = g.view_masks(width, height, 0.0, 0.0, 1.0, home, down=16, polar=view)
    return float(land.mean()), float(lit.mean())


def home_near(lat: float, lon: float, home: Any) -> Any | None:
    """The country's ground about the site, in degrees of arc from it (x east, y south); its far parts (an overseas
    department) left out. None without a country."""
    if home is None:
        return None
    from shapely import Point, box, union_all
    at = g.PolarProjection(lon, lat, 0.0, 0.0, 1.0)
    parts = [geo.map_geometry.polygon([at.ring(poly[0])]) for poly in home["polygons"]
             if abs((poly[0][0][0] - lon + 180) % 360 - 180) < 90]
    parts = [p for p in parts if not p.is_empty]
    if home.get("neutral"):      # every contested ground of the world is one entry of the data: the site's own alone
        parts = [p for p in parts if p.distance(Point(0, 0)) < NEUTRAL_NEAR]
    near = union_all(parts).intersection(box(-NEAR, -NEAR, NEAR, NEAR))
    return None if near.is_empty else near


def pin_x(ground: Any | None, span: float, width: int) -> float:
    """Where across the frame the pin stands: the middle, moved off it by up to PIN_ASIDE away from the country's
    middle, so a site at one end of its country leaves the frame to it."""
    if ground is None:
        return width / 2
    aside = max(-PIN_ASIDE, min(PIN_ASIDE, -ground.centroid.x / span * 0.8))
    return width * (0.5 + aside)


def row_boxes(title: Title) -> list[tuple[float, float, float, float]]:
    """The box of each row of the words, its letters' own width."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    rows = [(xy, t, title.font) for t, xy in title.rows] + [(xy, t, title.line_font) for t, xy in title.line]
    return [probe.textbbox(xy, t, font=font, anchor=title.anchor) for xy, t, font in rows]


def seen(ground: Any, span: float, x: float, width: int, height: int) -> float:
    """The share of the country's ground in view, the pin at `x` and where the words over it leave it."""
    from shapely import box
    per = span / width
    y = height * 0.42
    return float(ground.intersection(box(-x * per, -y * per, (width - x) * per, (height - y) * per)).area / ground.area)


def opening(span: float, clock: beat_cues.MapClock) -> float:
    """How many times the resting view (`span` degrees across) the first frame shows: the continent, or as much of it
    as the flight has time to cross."""
    most = min(OPENS[1], math.exp(FLIGHT_RATE * clock.settle))
    return min(max(OPENS[0], min(most, OPEN_SPAN / span)), max(1.0, OPEN_MOST / span))


def clock_now() -> beat_cues.MapClock:
    """The clock of the clip being drawn: its plan's own, else its length's."""
    plan = beat_cues.current()
    return plan.clock if plan is not None and plan.clock is not None else beat_cues.map_clock(g.clip_seconds())


def eased(x: float) -> float:
    """0 to 1 with no speed and no pull left at either end."""
    x = min(1.0, max(0.0, x))
    return x ** 3 * (x * (6 * x - 15) + 10)


def flown(t: float, clock: beat_cues.MapClock, pin: tuple[float, float], width: int, height: int
          ) -> tuple[float, float]:
    """Where on the frame the site is at `t`: from the middle of the first frame to its place in the layout, there as
    the pin meets the ground. (A layout holds Borobudur high, over its name: the flight opened on Antarctica.)"""
    left = 1 - eased(t / clock.pin)
    return pin[0] + (OPEN_AT[0] * width - pin[0]) * left, pin[1] + (OPEN_AT[1] * height - pin[1]) * left


def camera(t: float, clock: beat_cues.MapClock, wider: float = 1.0) -> float:
    """The view's scale at `t` (1: the resting view, as it lands): in from `wider`, eased both ways in log space, on a
    push that runs from the first frame to the last, so the move never stops."""
    return math.exp(-math.log(wider) * (1 - eased(t / clock.settle)) + DRIFT_RATE * (t - clock.settle))


def word_moments(clock: beat_cues.MapClock, last_s: float) -> tuple[float, ...]:
    """The moments the words' ground is looked at: as they start to show, the flight's last, at rest, at the end."""
    t = clock.name[0]
    return clock.settle, t, t + (clock.settle - t) / 3, t + (clock.settle - t) * 2 / 3, last_s


class Window:
    """The map about one site, large enough for every frame of every layout tried down to a view `widest` times the
    resting one, and the part of it a frame shows at a scale with the site at a point of the frame. `per`: the map's px
    to one of the frame's at rest."""

    def __init__(self, lat: float, lon: float, span: float, width: int, height: int,
                 pins: Sequence[tuple[float, float]], widest: float, per: float) -> None:
        self.size, self.span, self.per = (width, height), span, per
        reach = per * widest * 1.02
        left, up = max(x for x, _ in pins) * reach + 2, max(y for _, y in pins) * reach + 2
        self.extent = (math.ceil(left + (width - min(x for x, _ in pins)) * reach + 2),
                       math.ceil(up + (height - min(y for _, y in pins)) * reach + 2))
        self.site = (left, up)
        self.k = width / span
        self.project = g.PolarProjection(lon, lat, *self.site, self.k * per)

    def window(self, scale: float, pin: tuple[float, float]) -> tuple[float, float, float]:
        """(x0, y0, map px a frame px) of the map the frame shows at `scale` with the site at `pin`."""
        per = self.per / scale
        return self.site[0] - pin[0] * per, self.site[1] - pin[1] * per, per


class Shores(Window):
    """Whose ground the map is, SKETCH of the frame's size: SEA, HOME (the lit country) or OTHER (another country,
    disputed ground, their islands)."""

    def __init__(self, lat: float, lon: float, span: float, home: Any, width: int, height: int,
                 pins: Sequence[tuple[float, float]], widest: float) -> None:
        super().__init__(lat, lon, span, width, height, pins, widest, SKETCH)
        land, lit = g.view_masks(*self.extent, 0, 0, 1, home, polar=self.project)
        self.whose = np.where(lit, HOME, np.where(land, OTHER, SEA)).astype(np.uint8)

    def strip(self, scale: float, pin: tuple[float, float], height: float) -> Any:
        """The frame at `scale`, run on down to `height` px: what a higher pin brings up too. Off the map: OTHER."""
        x0, y0, per = self.window(scale, pin)
        size = (round(self.size[0] * SKETCH), round(height * SKETCH))
        step = per / SKETCH
        return cv2.warpAffine(self.whose, np.array([[step, 0, x0], [0, step, y0]], np.float64), size,
                              flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP, borderValue=OTHER)


class Sheet(Window):
    """The product's base map about the site, drawn for one scale of the view: its lines are as wide there as at 1."""

    def __init__(self, lat: float, lon: float, span: float, home: Any, width: int, height: int,
                 pins: Sequence[tuple[float, float]], widest: float, at: float) -> None:
        super().__init__(lat, lon, span, width, height, pins, widest, BASE_PER_PX * at)
        bw, bh = self.extent
        x0, y0, per = self.window(at, pins[0])
        shown = (x0, y0, x0 + width * per, y0 + height * per)
        every = frozenset(str(c.get("display") or "") for c in geo.countries())
        token = g._RELIEF_CTX.set(g.ReliefContext(base_per_px=BASE_PER_PX, frame_width=width))
        try:
            lit = mix(cast("tuple[int, int, int]", brand.HOME_TINT), cast("tuple[int, int, int]", brand.GOLD), HOME_LIT)
            base = g.relief_base(lat, lon, bw, bh, self.k * self.per, max(0.2, math.cos(math.radians(lat))), home,
                                 self.project, shown, transient=[], skip=every, polar=self.project, home_fill=lit,
                                 defer_loops=[], defer_px2=(SMALL_RING * BASE_PER_PX) ** 2, border_px=2)
        finally:
            g._RELIEF_CTX.reset(token)
        self.base = np.asarray(base.convert("RGB"))

    def shown(self, scale: float, pin: tuple[float, float], of: Any = None) -> Any:
        """The base (or another picture of its size, `of`) as the frame shows it, sampled at its exact window."""
        x0, y0, per = self.window(scale, pin)
        w, h = self.size
        return np.asarray(Image.fromarray(self.base if of is None else of).resize(
            (w, h), Image.Resampling.BICUBIC, box=(x0, y0, x0 + w * per, y0 + h * per)))


class Ground(Sheet):
    """The map for the whole flight: the resting view's own sheet, and one for each halving of the view on the way to
    the continent, each blended into the next as the view passes between them, so that a coast is as sharp and a border
    as fine on the first frame as on the last."""

    def __init__(self, lat: float, lon: float, span: float, home: Any, width: int, height: int,
                 pins: Sequence[tuple[float, float]], wider: float = 1.0) -> None:
        most = wider * math.exp(DRIFT_RATE * beat_cues.MAP_MOVE_S[1])
        super().__init__(lat, lon, span, home, width, height, pins, min(most, 2.0), 1.0)
        far = math.ceil(math.log2(most) - 1e-9)
        self.further = [Sheet(lat, lon, span, home, width, height, pins, min(most, 2.0 ** (k + 1)), 0.5 ** k)
                        for k in range(1, far + 1)] if len(g.frame_numbers(2)) > 1 else []     # the flight is drawn

    def frame(self, scale: float, pin: tuple[float, float], of: Any = None) -> Any:
        """The map (or another picture of the resting sheet's size, `of`) as the frame shows it at `scale`."""
        out = max(0.0, -math.log2(scale))
        if of is not None or out < 1e-3 or not self.further:
            return self.shown(scale, pin, of)
        sheets = [self, *self.further]
        k = min(int(out), len(sheets) - 2)
        return cv2.addWeighted(sheets[k].shown(scale, pin), 1 - (out - k), sheets[k + 1].shown(scale, pin), out - k, 0)

    def view(self, pin: tuple[float, float], scale: float = 1.0) -> Any:
        """The projection of the frame at `scale` (1: at rest)."""
        return g.PolarProjection(self.project.lon0, self.project.lat0, *pin, self.k * scale)


def extent_mask(ground: Ground, place: Mapping[str, Any]) -> Any | None:
    """A region's sourced extent on the base, cut to the land: its circle of "radius_km" about the place, or None
    where the place carries none with its source."""
    extent = place.get("extent")
    if not isinstance(extent, Mapping) or not extent.get("radius_km") or not extent.get("source"):
        return None
    lon, lat, km = float(place["lon"]), float(place["lat"]), float(extent["radius_km"])
    ring = [geo.map_geometry.GEODESIC.fwd(lon, lat, a, km * 1000)[:2] for a in range(0, 360, 3)]
    h, w = ground.base.shape[:2]
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon([ground.project(x, y) for x, y in ring], fill=255)
    land, _home = g.view_masks(w, h, 0, 0, 1, None, polar=ground.project)
    return np.where(land, np.asarray(mask), 0).astype(np.uint8)


_LINEAR = np.array([((v / 255 + 0.055) / 1.055) ** 2.4 if v > 10 else v / 255 / 12.92 for v in range(256)], np.float32)


def light_of(frame: Any) -> Any:
    """Each pixel's relative luminance (WCAG)."""
    return _LINEAR[frame] @ np.array([0.2126, 0.7152, 0.0722], np.float32)


def least_contrast(light: Any, box: Sequence[float], fill: Sequence[int]) -> float:
    """A light colour's contrast with the ground in `box` where it reads worst, its lightest thousandth. `light`: the
    frame's luminance."""
    part = light[max(0, int(box[1])):math.ceil(box[3]), max(0, int(box[0])):math.ceil(box[2])].ravel()
    own = float(light_of(np.array([[fill]], np.uint8))[0, 0])
    at = int(part.size * 0.999)
    return (own + 0.05) / (float(np.partition(part, at)[at]) + 0.05)


class Sea:
    """The one sea's name, riding its own water as the view drifts."""

    def __init__(self, label: Any, plate: Any, pin: tuple[float, float]) -> None:
        self.label, self.plate, self.pin = label, plate, pin
        x0, y0, x1, y1 = label.box
        self.centre = ((x0 + x1) / 2, (y0 + y1) / 2)
        self.mask = Mask(np.asarray(label.mask), label.origin)

    def moved(self, scale: float) -> tuple[Any, tuple[int, int]]:
        """The name's mask and its corner on a frame of this scale: its size kept, its middle on its own water."""
        dx, dy = ((c - p) * (scale - 1) for c, p in zip(self.centre, self.pin, strict=True))
        return self.mask.at(Move(dx, dy))

    def draw(self, im: Image.Image, scale: float, alpha: float) -> None:
        lay(im, tuple(self.plate.fill), *self.moved(scale), alpha)

    def at(self, scale: float, frame: Image.Image) -> Any:
        """The name as `frame` holds it, for its measured record."""
        mask, origin = self.moved(scale)
        return g._MaskPlate(self.plate.text, Image.fromarray(np.asarray(mask, np.uint8)), origin, self.plate.fill,
                            frame)


def dropped(t: float, clock: beat_cues.MapClock) -> Any:
    """The pin's pose: it falls PIN_DROP px onto the site, small at first, and lands at clock.pin with its squash, its
    bounce and its ripple (graphics.pin_motion). A short fall: from 156 px up it hung over Thailand on its way to
    Angkor."""
    high, fall_s, small = PIN_DROP
    left = (clock.pin - t) / fall_s
    if left <= 0:
        return replace(g.pin_motion(t, clock.pin - g.PIN_FALL_S), ripple_d=0.0, ripple_a=0.0)       # its ring: rung()
    u = max(0.0, 1 - left)
    size = small + (1 - small) * u
    return g.PinPose(-high * (1 - u * u), size, size, 0.4 + 0.6 * u, 0.0, 0.0, left <= 1, min(1.0, 2 * u))


def rung(t: float, clock: beat_cues.MapClock, last_s: float) -> tuple[float, float, float] | None:
    """The ring that runs out from the site at `t`: (px across, its line's width, its opacity) or None. One clear ring
    as the pin touches down, then a calm one each RING_EVERY_S while the map stands; each runs its whole way before the
    last frame or is not begun."""
    k = math.floor((t - clock.pin) / RING_EVERY_S)
    if k < 0:
        return None
    dur, from_d, to_d, wide, strong = CALM_RING if k else LANDING_RING
    began = clock.pin + k * RING_EVERY_S
    v = (t - began) / dur
    if v >= 1 or began + dur > last_s:
        return None
    return from_d + (to_d - from_d) * g._ease(v), wide, strong * (1 - v ** 3) * min(1.0, v / 0.12 if k else 1.0)


def ring_room(title: Title, pin: tuple[float, float], on_plate: bool, width: int, height: int, k: float) -> float:
    """How far (px) a ring may run from the pin's point: short of the words where they stand free on the sea (the plate
    lies over it), and of the captions."""
    x0, y0, x1, y1 = title.box
    words = math.hypot(max(x0 - pin[0], 0.0, pin[0] - x1), max(y0 - pin[1], 0.0, pin[1] - y1))
    return min(math.inf if on_plate else words, float(caption_band_top(width, height)) - pin[1]) - RING_AIR * k


def draw_ring(im: Image.Image, at: tuple[float, float], k: float, ring: tuple[float, float, float], room: float
              ) -> Image.Image:
    """The ring in the brand's gold, cased in INK (gold alone is lost on the lit country), its run held to `room`."""
    across, wide, alpha = ring
    from_d, most = LANDING_RING[1], LANDING_RING[2] if wide == LANDING_RING[3] else CALM_RING[2]
    held = min(1.0, max(0.0, 2 * room / k - from_d) / (most - from_d))
    r = (from_d + (across - from_d) * held) * k / 2 - (wide + RING_CASE) * k * (held < 1)
    if held < 0.25:
        return im

    def paint(d: Any, to: Any, ss: float) -> None:
        (cx, cy), w, case = to(*at), wide * k * ss, RING_CASE * wide / LANDING_RING[3] * k * ss
        for grown, tone, a in ((case, brand.INK, alpha), (0.0, brand.GOLD_LIGHT, alpha)):
            out = r * ss + w / 2 + grown
            d.ellipse([cx - out, cy - out, cx + out, cy + out], outline=(*tone, round(255 * a)),
                      width=max(1, round(w + 2 * grown)))
    reach = r + (wide + RING_CASE) * k + 3
    return cast(Image.Image, g._ss_composite(im, (at[0] - reach, at[1] - reach, at[0] + reach, at[1] + reach), paint))


def marked(t: float, clock: beat_cues.MapClock) -> tuple[float, tuple[float, float]]:
    """The site's mark while the view flies in on it: (its opacity, its ring (diameter, opacity)): one ring runs out
    from it, and it gives way as the pin meets the ground."""
    alpha = 1.0 - g._ease((t - clock.pin + g.TARGET_OUT_S) / g.TARGET_OUT_S)
    v = t / (clock.pin - g.TARGET_OUT_S)
    from_d = g.TARGET_D + 2 * g.TARGET_RING
    return alpha, (from_d + (g.TARGET_PULSE_D - from_d) * g._ease(v), 1.0 - v ** 1.5) if v < 1 else (0.0, 0.0)


@dataclass(frozen=True)
class Place:
    """Where the words stand: a view, on what ("sea", or "plate": the map's own dark plate at the pin), the framing,
    and its price."""
    view: View
    ground: str
    span: float
    price: float


def sea_places(shores: Shores, framed: Sequence[tuple[float, Sequence[tuple[float, Sequence[View]]]]], last_s: float,
               home: bool, clock: beat_cues.MapClock) -> list[Place]:
    """The views whose whole block of words stands on open sea at every moment it is seen, nearer the lit country's
    coast than any other's; best first. A name on another country's ground is that country's, and one inside its own but
    off its pin is a place there (operator, 2026-12-25: Damascus on Turkey, Alexandria in the middle of Egypt).
    `framed`: (degrees across, (price, views) of each setting of the words) of each framing tried."""
    moments = word_moments(clock, last_s)
    out = []
    for span, tries in framed:
        scales = [camera(t, clock, opening(span, clock)) for t in moments]
        pins = [v.pin for _p, tried in tries for v in tried]
        x, foot, head = pins[0][0], max(y for _x, y in pins), min(y for _x, y in pins)
        height = shores.size[1] + foot - head
        seen_at: dict[float, tuple[Any, Any]] = {}

        def looked(scale: float, x: float = x, foot: float = foot, height: float = height, span: float = span,
                   seen_at: dict[float, tuple[Any, Any]] = seen_at) -> tuple[Any, Any]:
            """Of the frame, and as far under it as the lowest pin brings up: how far the nearest ground of the lit
            country is from each point, and the nearest of any other."""
            key = round(scale, 3)
            if key not in seen_at:
                whose = shores.strip(scale * shores.span / span, (x, foot), height)
                far = [cv2.distanceTransform((whose != of).astype(np.uint8), cv2.DIST_L2, 3) if (whose == of).any()
                       else np.full(whose.shape, 1e6, np.float32) for of in (HOME, OTHER)]
                seen_at[key] = (far[0], far[1])
            return seen_at[key]

        def at_sea(view: View, scale: float, foot: float = foot) -> bool:
            b, y = view.title.box, foot - view.pin[1]
            near, other = looked(scale)
            x0, y0, x1, y1 = (max(0, round(v * SKETCH)) for v in (b[0], b[1] + y, b[2], b[3] + y))
            coast, foreign = float(near[y0:y1, x0:x1].min()), float(other[y0:y1, x0:x1].min())
            return min(coast, foreign) > BLOCK_AIR * SKETCH and (coast <= foreign or not home)
        for price, tried in tries:
            for view in tried:
                if all(at_sea(view, scale) for scale in scales):
                    out.append(Place(view, "sea", span, price + apart(view.title, view.pin, 1.0) / 20))
    return sorted(out, key=lambda one: one.price)


def plate_box(title: Title, k: float) -> tuple[float, float, float, float]:
    """The plate's own box: the words' with its margin."""
    pad = PLATE_PAD * k
    x0, y0, x1, y1 = title.box
    return x0 - pad, y0 - pad, x1 + pad, y1 + pad * 0.9


def plate_place(words: tuple[list[str], Any, list[str], Any], x: float, about: tuple[Any, Any],
                main: Sequence[float] | None, end: float, width: int, height: int, span: float, whole: bool,
                first: float) -> Place:
    """The words on the map's own dark plate, whose pointer is the pin: centred over it or under it, in the safe box, on
    the side that covers the least of another country at any moment of the move, then of the lit one, and leaves the
    country whole in the frame.
    `about`: the land and the lit country about the pin, which stands in the middle of a frame at an eighth of its size.
    `whole`: a country and no pin, so the plate stands on the country's middle. `first`: the view's scale as the plate
    starts to show."""
    x0, y0, x1, y1 = g.get_text_box(width, height)
    k = min(width, height) / 1080
    pad, head, air = PLATE_PAD * k, g.PIN_HEIGHT * PIN_K * k, PLATE_AIR * k
    box = title_at(*words, 0, 0, "ms").box
    half, tall = (box[2] - box[0]) / 2, box[3]
    middle = min(max(x, x0 + pad + half), x1 - pad - half)
    held = (y0 + y1) / 2
    ideal = (y0 + y1) / 2 if main is None else height * COUNTRY_AT - (main[1] + main[3]) / 2 * width / span
    over = max(y0 + tall + 2 * pad + air + head, min(y1 - pad, ideal))
    under = max(y0 + head, min(y1 - tall - 2 * pad - air, ideal))
    spots = [("on", held, held - tall / 2)] if whole else [
        ("over", over, over - head - air - pad - tall), ("under", under, under + air + pad)]
    out = []
    for name, pin_y, top in spots:
        title = title_at(*words, middle, top, "ms")
        b, under_it = plate_box(title, k), []
        for scale in (first, (first + 1) / 2, 1.0, end):        # from its first frame, the widest, to the last
            bx0, bx1 = (round(((v - x) / scale + width / 2) / 8) for v in (b[0], b[2]))
            by0, by1 = (round(((v - pin_y) / scale + height / 2) / 8) for v in (b[1], b[3]))
            under_it.append([float(m[max(0, by0):by1, max(0, bx0):bx1].mean()) for m in about])
        on_home, others = under_it[2][1], [land - lit for land, lit in under_it]
        foreign = 0.65 * others[2] + 0.35 * max(others)         # at rest, most of the beat; and at its worst moment
        left_out = main is not None and not in_frame(main, span, x, pin_y, end, width, height)
        out.append(Place(View(f"plate, {name}", title, (x, pin_y)), "plate", span, PLATE_ON[HOME] * on_home
                         + PLATE_ON[OTHER] * foreign + 2 * (name == "under") + 30 * left_out
                         + 2 * (len(words[0]) - 1) + span / 4))
    return min(out, key=lambda one: one.price)


def draw_plate(im: Image.Image, title: Title, k: float, alpha: float) -> Image.Image:
    """The dark plate under the words, crisp and rounded as the map's names have it (brand tokens plate.*)."""
    if alpha <= 0:
        return im
    big = 4
    x0, y0, x1, y1 = plate_box(title, k)
    ox, oy = math.floor(x0), math.floor(y0)
    size = (math.ceil(x1) - ox, math.ceil(y1) - oy)
    mask = Image.new("L", (size[0] * big, size[1] * big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [(x0 - ox) * big, (y0 - oy) * big, (x1 - ox) * big - 1, (y1 - oy) * big - 1],
        radius=float(tok("plate.radius")) * k * big, fill=255)
    held = max(float(tok("plate.held")), PLATE_HELD) * alpha
    shown = np.asarray(mask.resize(size, Image.Resampling.LANCZOS), np.float32) * held
    im.paste(brand.INK, (ox, oy), Image.fromarray((shown + 0.5).astype(np.uint8)))
    return im


def under_names(pin: tuple[float, float], end: float, air: float, width: int, height: int) -> Any:
    """The ground no name may be set on at rest, for a finder that keeps `air` px from it: every name rides its ground
    away from the pin until the last frame (at the view's scale `end`), and there its foot still stands on or over the
    graphics' floor (graphics.get_text_bounds), the space over the captions. Judged at rest alone, a sea's name low on
    the map ended 9 px under it (rc97)."""
    floor = g.get_text_bounds(width, height)[1]
    return 0.0, pin[1] + (floor - pin[1]) / max(end, 1.0) + air, float(width), float(height)


def neighbours(rest: Image.Image, view: Any, home: Any, taken: Sequence[Any], pin: tuple[float, float], width: int,
               height: int, k: float, end: float) -> list[tuple[str, TextPlate]]:
    """At most NEIGHBOURS neighbours' names, each on its own ground (graphics.close_neighbours), clear of the words, the
    pin and the sea's name, over the captions to the last frame, and only where the bare land reads it."""
    head = g.PIN_HEIGHT * PIN_K * k
    keep = [*taken, (pin[0] - head, pin[1] - head * 1.4, pin[0] + head, pin[1] + head * 0.6),
            under_names(pin, end, g.MARKER_LABEL_CLEAR * k, width, height)]
    found = g.close_neighbours(width, height, home, view, keep, set(), NEIGHBOURS, pin)
    out = []
    for name in found:
        rows = [(nm, pl) for nm, pl in g.neighbour_plates(rest, [name])]
        for _nm, pl in rows:
            # its calmed field would stay behind while the name rides its land
            pl.ground = None          # type: ignore[attr-defined]
        if all(float(pl.measure(pl.draw(rest)) or 0.0) >= brand.TEXT_CONTRAST for _nm, pl in rows):
            out += rows
    return out


def riding(plate: TextPlate, scale: float, pin: tuple[float, float]) -> TextPlate:
    """A name on the land under it, on a frame of this scale: its size kept, its middle on its own ground."""
    cx, cy = (plate.box[0] + plate.box[2]) / 2, (plate.box[1] + plate.box[3]) / 2
    moved = plate.shifted((cx - pin[0]) * (scale - 1), (cy - pin[1]) * (scale - 1))
    return moved


def seas(rest: Image.Image, view: Any, land: Any, title: Title, pin: tuple[float, float], width: int, height: int,
         k: float, on_plate: bool, name: str, end: float) -> list[Sea]:
    """The sea named: the first of the waters in view that holds its name clear of the words and the pin, and over the
    captions to the last frame (graphics.water_labels: whole on its own water). Beside a plate, which stands on a sea
    and hides some of it, two."""
    head = g.PIN_HEIGHT * PIN_K * k
    x0, y0, x1, y1 = plate_box(title, k) if on_plate else title.box
    # a sea's name keeps WATER_CLEAR from every word (graphics.water_labels); from the plate's clean edge, SEA_PLATE
    side, off = ((SEA_PLATE - g.WATER_CLEAR) * k,) * 2 if on_plate else (0.0, SEA_OFF * k)
    keep = [(x0 - side, y0 - off, x1 + side, y1 + off),
            (pin[0] - head, pin[1] - head * 1.3, pin[0] + head, pin[1] + head * 0.6),
            under_names(pin, end, g.WATER_CLEAR * k, width, height)]
    out = []
    found = [label for label in g.water_labels(width, height, view.inverse, land, keep, to_frame=view, site=pin)
             if geo.fold(label.name).casefold() != geo.fold(name).casefold()]           # the place itself (Weddell Sea)
    for label in found[:2 if on_plate else 1]:
        got = g.water_plate(rest, label)
        if got is not None:
            out.append(Sea(label, got[1], pin))
    return out


def words_read(ground: Ground, view: View, wider: float, on: str, n: int, k: float) -> list[list[float]]:
    """Every row's contrast on the map as drawn (its plate with it): as the words are in, as the view lands, between
    there and the end, and on the last frame."""
    out = []
    last_s, clock = (n - 1) / VIDEO_FPS, clock_now()
    tones = [cast("tuple[int, int, int]", c) for c in (brand.BONE, brand.GOLD_LIGHT)]
    for t in (clock.name[1], clock.settle, (clock.settle + last_s) / 2, last_s):
        under = Image.fromarray(ground.frame(camera(t, clock, wider), view.pin).copy())
        light = light_of(np.asarray(draw_plate(under, view.title, k, 1.0) if on == "plate" else under))
        out.append([round(least_contrast(light, box, tones[row >= len(view.title.rows)]), 2)
                    for row, box in enumerate(row_boxes(view.title))])
    return out


def _plates(ground: Image.Image, title: Title) -> list[tuple[str, TextPlate]]:
    """The words' plates, with no halo: their ground reads them."""
    sets = (("place", title.rows, title.font, brand.BONE), ("region", title.line, title.line_font, brand.GOLD_LIGHT))
    return [(what, plan_text(ground, xy, t, font, fill, title.anchor, target=0.0))
            for what, rows, font, fill in sets for t, xy in rows]


def render(place: dict[str, Any], out: Path, width: int, height: int) -> Path | None:
    """The clip for the beat it is on (beat_cues.current: its exact length), or its designed six seconds."""
    kind = geo.place_kind(place)
    if kind == "unknown":
        log.warning("Map: what %r is (a place, a region) is not known; no map.", place.get("label"))
        return None
    plan = beat_cues.current()
    said = plan.place if plan is not None and plan.place else {"name": str(place.get("label") or ""), "level": "site"}
    drawn = drawable(place, said, width, height)
    if drawn is None:
        log.warning("Map: no name of %r can be drawn; no map, its beat keeps a photograph.", place.get("label"))
        return None
    said = drawn
    with geo.detail_view():
        return _render(*g.resolved_site(place), said, kind, Path(out), width, height)


LEVELS = {"site": "label", "city": "city", "region": "region", "country": "country"}     # narrowest first


def drawable(place: Mapping[str, Any], said: Mapping[str, str], width: int, height: int) -> dict[str, str] | None:
    """`said` where the display face can draw its name and the frame can hold it, else the site by its city (a label in
    another script, or of nine words). None: neither; a site is never named by its region or its country."""
    from .font_engine import GlyphRefused
    city = [("city", str(place.get("city") or ""))] if said["level"] == "site" else []
    for level, name in ((said["level"], said["name"]), *city):
        try:
            if name.strip() and (title_sizes(name, "", width, height) or plate_words(name, "", width, height)):
                return {**said, "name": name, "level": level}
        except GlyphRefused:
            pass
        log.info("Map: the name %r cannot be drawn.", name)
    return None


def as_said(place: Mapping[str, Any], said: Mapping[str, str]) -> dict[str, Any]:
    """The place under the name its beat gives it (beat_cues.place_said): a wider name takes nothing narrower with it
    into the line under it."""
    drop = {"site": (), "city": ("city", "region"), "region": ("city", "region"), "country": ("city", "region")}
    return {**{key: v for key, v in place.items() if key not in drop[said["level"]]}, "label": said["name"]}


def chosen(name: str, line: str, lat: float, lon: float, home: Any, contested: bool, whole: bool, n: int, width: int,
           height: int) -> tuple[Place, Ground, float, float]:
    """(where the words stand, the map drawn for it, the pin's lat, lon): on open sea close beside the pin (sea_places),
    else on the plate at the pin. On contested ground, whose coast is no country's, the plate; so for a country."""
    k = min(width, height) / 1080
    frame_home = home if home is not None or not contested else geo.ground_at(lon, lat)
    last_s, clock = (n - 1) / VIDEO_FPS, clock_now()
    end = camera(last_s, clock)
    span, lat, lon = span_for(lat, lon, frame_home, width, height, home is None and not contested, whole, end)
    near = home_near(lat, lon, frame_home)
    settings = [(FORM_PRICE * f + SIZE_PRICE * (1 - words[1].size / largest), words)
                for f, form in enumerate(line_forms(line)) for sizes in (title_sizes(name, form, width, height),)
                for largest in (max((w[1].size for w in sizes), default=1.0),) for words in sizes]
    main = None if near is None else main_box(near)
    if main is not None and not in_frame(main, span, pin_x(near, span, width), None, end, width, height):
        main = None                         # a country too wide for the frame: no view holds it whole
    framed = []
    shown = lit_share(lat, lon, span, frame_home, width, height)[1] if frame_home is not None else 1.0
    for share, price in FRAMINGS if not contested and not whole else ():
        if share < 1 and lit_share(lat, lon, span * share, frame_home, width, height)[1] < min(shown, SHAPE) * 0.9:
            continue                        # a closer look never loses the shape that tells where this is
        across, x = span * share, pin_x(near, span * share, width)
        at = None if main is None else height * COUNTRY_AT - (main[1] + main[3]) / 2 * width / across
        tried = [(price + p, [v for v in views(words, x, width, height, at)
                              if main is None or in_frame(main, across, v.pin[0], v.pin[1], end, width, height)])
                 for p, words in settings]
        if any(vs for _p, vs in tried):
            framed.append((across, tried))
    best: Place | None = None
    if framed:
        all_pins = [v.pin for _s, tries in framed for _p, vs in tries for v in vs]
        far = max(s for s, _t in framed)
        widest = max(s / far / camera(clock.name[0], clock, opening(s, clock)) for s, _t in framed)
        shores = Shores(lat, lon, far, home, width, height, all_pins, max(1.0, widest))
        best = next(iter(sea_places(shores, framed, last_s, home is not None, clock)), None)
    if best is None:                        # no open sea beside the pin on any view: the map's own plate at the pin
        x0, _y0, x1, _y1 = g.get_text_box(width, height)
        about: dict[float, tuple[Any, Any]] = {}
        for words in plate_words(name, line, width, height):
            box = title_at(*words, 0, 0, "ms").box
            side = (box[2] - box[0]) / 2 + PLATE_PAD * k
            # the pin where its country leaves the most in view, or nearer the middle: the plate stands centred over it
            wanted = (pin_x(near, span, width), (x0 + x1) / 2, x0 + side, x1 - side)
            for x in {min(max(v, x0 + side), x1 - side) for v in wanted}:
                across = span
                while main is not None and across < WHOLE_MOST * 1.3 and not in_frame(main, across, x, None, end,
                                                                                      width, height):
                    across *= 1.03
                if across not in about:
                    about[across] = g.view_masks(width, height, 0.0, 0.0, 1.0, home, down=8, polar=g.PolarProjection(
                        lon, lat, width / 2, height / 2, width / across))
                one = plate_place(words, x, about[across], main, end, width, height, across, whole,
                                  camera(clock.name[0], clock, opening(across, clock)))
                best = one if best is None or one.price < best.price else best
        if best is None:
            raise g.refuse_map("map_title_refused", f"no plate in the frame holds {name!r} and {line!r}")
    pins = [best.view.pin, flown(0.0, clock, best.view.pin, width, height)]
    return best, Ground(lat, lon, best.span, home, width, height, pins, opening(best.span, clock)), lat, lon


def _render(place: dict[str, Any], home: Any, contested: bool, said: Mapping[str, str], kind: str, out: Path,
            width: int, height: int) -> Path | None:
    k = min(width, height) / 1080
    lat, lon = float(place["lat"]), float(place["lon"])
    # the line speaks of the country, or the topic is one: no site is pointed at
    # (its own name only: geo's hints hold a country's regions too, and Easter Island is no Chile)
    whole = said["level"] == "country" or (home is not None and geo.fold(said["name"]).casefold() in {
        geo.fold(str(home.get(key) or "")).casefold() for key in ("display", "full_name")})
    if whole:
        if home is None:
            log.warning("Map: the beat names a country and the site stands on none; no map.")
            return None
        own = home_near(lat, lon, home)
        if own is None:
            return None
        middle = own.centroid
        lon, lat = g.PolarProjection(lon, lat, 0.0, 0.0, 1.0).inverse(middle.x, middle.y)
    n = g.clip_frames()
    name, line = place_lines(as_said(place, said), home, contested)
    line = said_line(line, said)
    best, ground, lat, lon = chosen(name, line, lat, lon, home, contested, whole, n, width, height)
    last_s, clock = (n - 1) / VIDEO_FPS, clock_now()
    title, pin, wider = best.view.title, best.view.pin, opening(best.span, clock)
    line = " ".join(t for t, _xy in title.line)
    log.info("Map: the words on %s (%s), the view %.2f degrees across.", best.ground, best.view.name, best.span)

    view, end = ground.view(pin), camera(last_s, clock)
    on_plate = best.ground == "plate"
    rest = Image.fromarray(ground.frame(1.0, pin).copy())
    if on_plate:
        rest = draw_plate(rest, title, k, 1.0)
    reads = words_read(ground, best.view, wider, best.ground, n, k)
    plates = _plates(rest, title)
    land, home_on = g.view_masks(width, height, 0.0, 0.0, 1.0, home, polar=view)
    waters = seas(rest, view, land, title, pin, width, height, k, on_plate, name, end)
    words_held = [plate_box(title, k) if on_plate else title.box, *(sea.label.box for sea in waters)]
    beside = [] if home is None else neighbours(rest, view, home, words_held, pin, width, height, k, end)
    region = extent_mask(ground, place) if kind == "area" and said["level"] in ("site", "region") else None

    def share(t: float, span: tuple[float, float]) -> float:
        return float(g._ease((t - span[0] + 1 / VIDEO_FPS) / (span[1] - span[0])))      # begun on its first frame

    room = ring_room(title, pin, on_plate, width, height, k)
    # Use the same rim for the entire drop, even as the camera, ripple and target move.
    ink_edge = region is None and not whole and g._pin_needs_ink(rest, pin, PIN_K * k)

    def draw(i: int) -> Image.Image:
        t = i / VIDEO_FPS
        scale, site = camera(t, clock, wider), flown(t, clock, pin, width, height)
        frame = ground.frame(scale, site)
        if region is not None and t > clock.pin:
            a = share(t, (clock.pin, clock.around[1]))
            cut = ground.frame(scale, pin, region).astype(np.float32)[..., None] / 255.0
            edge = cv2.morphologyEx((cut[..., 0] > 0.5).astype(np.uint8), cv2.MORPH_GRADIENT,
                                    np.ones((5, 5), np.uint8)).astype(np.float32)[..., None]
            tone = np.array(brand.GOLD, np.float32)
            laid = np.maximum(cut * 0.45, edge) * a
            frame = (frame * (1 - laid) + tone * laid).astype(np.uint8)
        before = camera(max(0, i - 1) / VIDEO_FPS, clock, wider)
        after = camera((i + 1) / VIDEO_FPS, clock, wider)
        im = g.shuttered(Image.fromarray(frame), after / before, site, STREAK_PX)
        ring_now = rung(t, clock, last_s) if region is None and not whole else None
        if ring_now:                # on the ground: under every name, the pin and the plate
            im = draw_ring(im, site, k, ring_now, room)
        beside_in = share(t, clock.around) if t > clock.around[0] else 0.0
        for sea in waters if beside_in else ():
            sea.draw(im, scale, beside_in)
        if region is None and not whole:
            there, ring = marked(t, clock)
            if there > 0:
                im = g._draw_target(im, site, k, there, ring)
            im = g._draw_pin(im, site, PIN_K * k, dropped(t, clock), ink_edge=ink_edge)
        if t < clock.name[0]:
            return im
        down = -WORDS_DROP * k * (1 - share(t, clock.name))
        if on_plate:
            im = draw_plate(im, title.moved(0, down), k, share(t, clock.name))
        rows = [(riding(pl, scale, pin), beside_in, Move()) for _name, pl in beside if beside_in]
        for name_, plate in plates:
            rows.append((plate, share(t, clock.name if name_ == "place" else clock.line), Move(dy=down)))
        return g.draw_set(im, rows)

    last: list[Image.Image] = []

    def frames():
        for i in g.frame_numbers(n):
            im = draw(i)
            if i == n - 1:
                last.append(im)
            yield im
    made = g._encode(frames(), out, n, width=width, height=height)
    final = last[0] if last else draw(n - 1)
    measured: list[tuple[str, Any]] = list(plates)
    measured += [(f"water_{sea.label.name}", sea.at(end, final)) for sea in waters]
    measured += [(nm, riding(pl, end, pin)) for nm, pl in beside]
    g.record_contrast(out, final, measured)
    head = g.PIN_HEIGHT * PIN_K * k
    if region is None and not whole:
        g.record_nontext(out, final, [("marker", g.mark_mask((width, height), lambda d: d.polygon(
            g.pin_outline(pin, PIN_K * k), fill=255)))])
    items = [graphic_timing.item(nm, pl.text, *(clock.name if nm == "place" else clock.line)) for nm, pl in plates]
    items += [graphic_timing.item(f"water_{sea.label.name}", sea.label.name, *clock.around, ambient=True)
              for sea in waters]
    items += [graphic_timing.item(nm, pl.text, *clock.around, ambient=True) for nm, pl in beside]
    graphic_timing.write(out, "map", items)
    # the names as the independent checker reads them (tests/geo_truth.py): the home's, in the words or why it is not,
    # and every sea's and neighbour's with the points of the ground under it
    said_home = "" if home is None or not any(
        geo._hint_matches(home, part) or part == home.get("full_name") for part in [name, line, *line.split(", ")]
    ) else str(home["display"]).upper()
    checks = [("water", sea.label.name.upper(), sea.label.box,
               g.water_name_fault(sea.label.name, sea.label.box, view.inverse, land)) for sea in waters]
    checks += [("neighbour", nm.removeprefix("neighbour_"), pl.box, "") for nm, pl in beside]
    Path(str(out) + ".layout.json").write_text(json.dumps({
        "form": "card", "kind": kind, "label": name, "line": line, "words": best.view.name,
        "on": best.ground, "reads": reads, "said": dict(said), "anchor": list(pin),
        "anchor_lonlat": [lon, lat], "label_box": list(plate_box(title, k) if on_plate else title.box),
        "marker_box": [pin[0] - head / 3, pin[1] - head, pin[0] + head / 3, pin[1]], "span_close": best.span,
        "home": None if home is None else str(home.get("display") or ""), "contested": contested,
        "home_share": round(float(home_on.mean()), 3), "water": [sea.label.name for sea in waters],
        "neighbours": sorted({nm.removeprefix("neighbour_") for nm, _pl in beside}),
        "pin": region is None and not whole,
        "country": {"text": said_home} if said_home else None,
        "home_drop": ("contested ground: no claimant is named" if contested else
                      "open sea: no country's ground at the site" if home is None else ""),
        "name_checks": [{"kind": what, "text": text, "box": list(box), "fault": fault,
                         "lonlat": [list(view.inverse(x_, y_)) for x_, y_ in g.name_check_points(box)]}
                        for what, text, box, fault in checks],
        "settled_s": round(clock.settle, 3), "pin_s": round(clock.pin, 3), "opens": round(best.span * wider, 1),
        "beat_s": round(n / VIDEO_FPS, 3)}, indent=1), encoding="utf-8", newline="\n")
    return made
