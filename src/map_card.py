"""
src/map_card.py
===============
The Reel's locator map (rc92, graphics redesign release B): where it is, read in one look.

The place's name large, one line that says where that is, the country lit and toned so that the pin leads, at most one
sea named, and nothing else: no neighbours' names, no globe, no name of the country on its own ground. The frame opens
on the map already moving about the pin, is settled by SETTLE_S and then drifts to its last frame.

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
from dataclasses import dataclass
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
from .typography import TextPlate, cap_height, fit_text, plan_text

log = logging.getLogger(__name__)

SETTLE_S = 1.4          # s: the camera's move is over
OPEN_WIDER = 1.5        # the first frame shows this many times the resting view
OPEN_COUNTRY = 1.12     # and where the words stand on the country itself: they are on it from the first frame
DRIFT_RATE = 0.035      # of the view a second: a push the eye can see, to the last frame
BASE_PER_PX = 1.18      # base px per frame px at rest (the push samples past 1:1)
PIN_IN_S = 0.30         # s: the pin grows on its own spot from the first frame; it is never seen anywhere else
PIN_K = 1.3             # the pin against the locator's
WORDS_IN = (0.0, 0.25)  # s: the name comes in over this from the first frame (a place name may lead)
LINE_IN = (0.15, 0.4)
SEA_IN = (0.9, 1.3)
AREA_IN = (0.35, 0.9)
HOME_LIT = 0.50         # the lit country's fill, this far from the map's own tone to the brand's gold
SMALL_RING = 24         # px: a ring of border smaller than this is not drawn (Baikonur's lease: a stray circle)
TITLE_ROWS = 3
PLACE = 5.6             # the contrast asked of the ground on the sketch, where a thin line is fainter than as drawn
BLOCK_AIR = 14          # px round the words that are the same ground as under them
SKETCH = 0.5            # of the frame's size: the map drawn small, to judge the words' places on it
CLOSE_LOOKS = 3         # framings whose best places are proved on the map drawn whole, before the plate is taken
GROUND_PRICE = {"sea": 0.0, "country": 3.0}     # what the words' ground costs the picture
SEA, HOME, OTHER = 0, 1, 2      # whose ground a point of the map is: no land, the lit country, any other
PLATE_ON = {HOME: 10.0, OTHER: 40.0}            # and what the plate costs, whole on the one or the other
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
LINE_LEAST = 44         # and for a country's name that has to break between its words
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
WHOLE_OPENS = 3.2       # times the locator's own framing, at the most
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
    if contested:
        parts = [p for p in parts if geo.find_country(p) is None and geo.find_country(p, source=True) is None
                 and geo.fold(p) != geo.fold(said)]
    # "Upper Egypt, Egypt" and "Alexandria / Alexandria Governorate" say a name twice
    parts = [p for p in parts if not (country and geo.fold(p).endswith(" " + geo.fold(country)))
             and not geo.fold(p).startswith(geo.fold(name) + " ")]
    parts = [p for p in [*parts, country] if p and geo.fold(p) != geo.fold(name)]
    kept: list[str] = []
    for p in parts:
        if not any(geo.fold(p) == geo.fold(q) for q in kept):
            kept.append(p)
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
    halves = line.rsplit(", ", 1)
    most = max(LINE_PX[1], min(LINE_PX[0], round(font.size * LINE_SHARE)))
    for px in range(most, LINE_PX[1] - 1, -2):
        f_line = g.place_font(px)
        for rows in ([line], [halves[0] + ",", halves[1]] if len(halves) > 1 else [line]):
            if all(probe.textlength(row, font=f_line) <= room for row in rows):
                return lines, font, rows, f_line
    # a country of many words ("French Southern and Antarctic Lands"): whole, broken between its words; two names of one
    # place ("Constantinople / Istanbul") give way to one of them instead (line_forms)
    words = line.split() if " / " not in line else []
    for px in range(most, LINE_LEAST - 1, -2):
        f_line = g.place_font(px)
        ways = [[" ".join(words[:k]), " ".join(words[k:])] for k in range(1, len(words))]
        fits = [w for w in ways if all(probe.textlength(row, font=f_line) <= room for row in w)]
        if fits:
            return lines, font, min(fits, key=lambda w: max(probe.textlength(row, font=f_line) for row in w)), f_line
    raise g.refuse_map("map_title_refused", f"the line {line!r} does not fit under the name")


def line_forms(line: str) -> list[str]:
    """The line under the name, whole, then with one half of an "A / B" (its later, present name first), then the
    country alone: the first that fits is drawn."""
    parts = line.split(", ")
    halves = [[p.split(" / ")[k].strip() if " / " in p else p for p in parts] for k in (-1, 0)]
    return list(dict.fromkeys([line, *(", ".join(dict.fromkeys(h)) for h in halves if " / " in line), parts[-1]]))


def fitting_lines(name: str, line: str, width: int, height: int) -> list[str]:
    """The forms of `line` that stand under the name, the whole one first, else refuse_map with what does not fit."""
    refused: g.LayoutError | None = None
    fit = []
    for form in line_forms(line):
        try:
            set_title(name, form, width, height)
            fit.append(form)
        except g.LayoutError as e:
            refused = refused or e
    if not fit:
        raise refused or g.refuse_map("map_title_refused", f"{name!r} does not fit the frame at any size")
    return fit


def plate_words(name: str, line: str, width: int, height: int) -> tuple[list[str], Any, list[str], Any] | None:
    """The words as the map's plate holds them, wide rather than tall: the name in the places' own face, at its largest
    step, on PLATE_ROWS rows at the most, and under it, on one row, the first form of the line that fits."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    room = PLATE_ROOM * width / 1080
    upper = name.upper().replace("'", "\u2019")
    words = upper.split()
    ways = [[upper], *([" ".join(words[:k]), " ".join(words[k:])] for k in range(1, len(words)))]
    for px in g.site_steps(width, height):
        if px > PLATE_NAME * width / 1080:
            continue
        f_name = g.place_font(px)
        wide = {k: max(probe.textlength(row, font=f_name) for row in way) for k, way in enumerate(ways)}
        fit = [k for k, w in wide.items() if w <= room]
        if not fit:
            continue
        rows = ways[0 if 0 in fit else min(fit, key=lambda k: wide[k])]
        if not line:
            return rows, f_name, [], None
        for sizes in PLATE_LINES:
            for form in line_forms(line):
                for size in sizes:
                    f_line = g.place_font(round(size * width / 1080))
                    if probe.textlength(form, font=f_line) <= room:
                        return rows, f_name, [form], f_line
    return None


def title_sizes(name: str, line: str, width: int, height: int) -> list[tuple[list[str], Any, list[str], Any]]:
    """The words at the largest type that holds them, then at up to two smaller settings (another size or another
    break) for a view with no calm place for the largest."""
    out: list[tuple[list[str], Any, list[str], Any]] = []
    for smaller in range(24):
        try:
            words = set_title(name, line, width, height, smaller)
        except g.LayoutError:
            break
        if all((words[0], words[1].size) != (w[0], w[1].size) for w in out):
            out.append(words)
        if len(out) > 1 and words[1].size < TITLE_LEAST:
            return out[:-1]
        if len(out) == 3:
            break
    return out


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


def views(words: tuple[list[str], Any, list[str], Any], x: float, width: int, height: int, whole: bool = False,
          at: float | None = None) -> list[View]:
    """The places the words may take about a pin at `x`: over it or under it, from the left margin to the right, at
    each height the box leaves them, clear of the pin. `whole`: a country with no pin, its middle in the middle of
    the box and its name anywhere. `at`: the pin's height that holds the country in the middle of the frame."""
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
    if whole:
        ranges = [("on", (y0 + y1) / 2, float(y0), y1 - tall)]
    out = []
    for name, pin_y, lo, hi in ranges:
        for j in range(max(1, int((hi - lo) / step) + 1)):
            for side, edge, anchor in edges:
                title = at_left.moved(edge - x0, round(lo + step * j)) if anchor == "ls" else \
                    at_right.moved(0, round(lo + step * j))
                out.append(View(f"{name}, {side} {edge:.0f}, {j}", title, (x, pin_y)))
    return out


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
    most = COUNTRY_MOST if whole else min(WHOLE_MOST, span * WHOLE_OPENS)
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


def camera(t: float, wider: float = OPEN_WIDER) -> float:
    """The view's scale at `t` (1: the resting view at SETTLE_S): in from `wider`, eased both ways in log space, on a
    push that runs from the first frame to the last, so the move never stops."""
    u = g.ease_in_out(t / SETTLE_S)
    return math.exp(-math.log(wider) * (1 - u) + DRIFT_RATE * (t - SETTLE_S))


class Ground:
    """The product's base map about one site, large enough for every frame of every layout, and its frames: the base
    seen at a scale, the site standing at a point of the frame."""

    def __init__(self, lat: float, lon: float, span: float, home: Any, width: int, height: int,
                 pins: Sequence[tuple[float, float]], wider: float = OPEN_WIDER, detail: float = 1.0) -> None:
        """`detail`: the base drawn at this share of its scale (a sketch to judge the words' places on)."""
        self.size, self.home, self.span, self.pins = (width, height), home, span, frozenset(pins)
        self.per = BASE_PER_PX * detail
        reach = self.per / camera(0.0, wider)
        left, up = max(x for x, _ in pins) * reach + 2, max(y for _, y in pins) * reach + 2
        bw = math.ceil(left + (width - min(x for x, _ in pins)) * reach + 2)
        bh = math.ceil(up + (height - min(y for _, y in pins)) * reach + 2)
        kx = width / span * self.per
        self.site = (left, up)
        self.project = g.PolarProjection(lon, lat, *self.site, kx)
        self.k = width / span
        x0, y0, per = self.window(1.0, pins[0])
        rest = (x0, y0, x0 + width * per, y0 + height * per)
        every = frozenset(str(c.get("display") or "") for c in geo.countries())
        token = g._RELIEF_CTX.set(g.ReliefContext(base_per_px=self.per, frame_width=width))
        try:
            lit = mix(cast("tuple[int, int, int]", brand.HOME_TINT), cast("tuple[int, int, int]", brand.GOLD), HOME_LIT)
            base = g.relief_base(lat, lon, bw, bh, kx, max(0.2, math.cos(math.radians(lat))), home, self.project, rest,
                                 transient=[], skip=every, polar=self.project, home_fill=lit, defer_loops=[],
                                 defer_px2=(SMALL_RING * self.per) ** 2,
                                 border_px=2)
        finally:
            g._RELIEF_CTX.reset(token)
        self.base = np.asarray(base.convert("RGB"))

    def whose(self) -> Any:
        """The base's ground by whose it is: SEA, HOME or OTHER (another country, disputed ground, their islands)."""
        h, w = self.base.shape[:2]
        land, lit = g.view_masks(w, h, 0, 0, 1, self.home, polar=self.project)
        return np.where(lit, HOME, np.where(land, OTHER, SEA)).astype(np.uint8)

    def window(self, scale: float, pin: tuple[float, float]) -> tuple[float, float, float]:
        """(x0, y0, base px a frame px) of the base the frame shows at `scale` with the site at `pin`."""
        per = self.per / scale
        return self.site[0] - pin[0] * per, self.site[1] - pin[1] * per, per

    def frame(self, scale: float, pin: tuple[float, float], of: Any = None) -> Any:
        """The base (or another picture of its size, `of`) as the frame shows it, sampled at its exact window."""
        x0, y0, per = self.window(scale, pin)
        src = self.base if of is None else of
        soft = Image.fromarray(src)
        w, h = self.size
        return np.asarray(soft.resize((w, h), Image.Resampling.BICUBIC, box=(x0, y0, x0 + w * per, y0 + h * per)))

    def strip(self, scale: float, pin: tuple[float, float], height: float, of: Any, resample: Any) -> Any:
        """`of`, a picture of the base's size, as the frame at `scale` shows it, run on down to `height` px at SKETCH of
        its size: what a higher pin brings up too. Off the drawn map it is 255: no place for a word."""
        x0, y0, per = self.window(scale, pin)
        size = (round(self.size[0] * SKETCH), round(height * SKETCH))
        out = np.full((size[1], size[0], *of.shape[2:]), 255, np.uint8)
        bh, bw = of.shape[:2]
        cx0, cy0 = (math.ceil(max(0.0, -v / per * SKETCH)) for v in (x0, y0))
        cx1 = math.floor(min(size[0], (bw - x0) / per * SKETCH))
        cy1 = math.floor(min(size[1], (bh - y0) / per * SKETCH))
        if cx1 > cx0 and cy1 > cy0:
            box = (x0 + cx0 / SKETCH * per, y0 + cy0 / SKETCH * per, x0 + cx1 / SKETCH * per, y0 + cy1 / SKETCH * per)
            out[cy0:cy1, cx0:cx1] = np.asarray(Image.fromarray(of).resize((cx1 - cx0, cy1 - cy0), resample, box=box))
        return out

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


def fills(ink: bool) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """The colours of the name and of the line under it: bone and light gold on the dark map, INK on the lit country."""
    pair = (brand.INK, brand.INK) if ink else (brand.BONE, brand.GOLD_LIGHT)
    return cast("tuple[tuple[int, int, int], tuple[int, int, int]]", pair)


def least_contrast(light: Any, box: Sequence[float], fill: Sequence[int], down: float = 1.0) -> float:
    """A colour's contrast with the ground in `box` where it reads worst: its lightest thousandth under a light colour
    (the lit country, a coast, a border), its darkest under a dark one (a lake). `light`: the ground's luminance, at
    1/`down` of the frame."""
    y0, y1 = max(0, int(box[1] / down)), int(math.ceil(box[3] / down))
    x0, x1 = max(0, int(box[0] / down)), int(math.ceil(box[2] / down))
    part = light[y0:y1, x0:x1]
    if part.size == 0:
        return 1.0
    own = float(light_of(np.array([[fill]], np.uint8))[0, 0])
    worst = float(np.partition(part.ravel(), int(part.size * 0.999) if own > 0.18 else int(part.size * 0.001))[
        int(part.size * 0.999) if own > 0.18 else int(part.size * 0.001)])
    return (max(own, worst) + 0.05) / (min(own, worst) + 0.05)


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


def pin_grown(t: float) -> Any:
    """The pin's pose: it grows on its own spot, its tip on the site from the first frame, then one ripple."""
    size = max(0.35, g.ease_out_back(0.12 + 0.88 * t / PIN_IN_S)) if t < PIN_IN_S else 1.0
    from_d, to_d, ripple_s = g.PIN_RIPPLE
    v = (t - PIN_IN_S) / ripple_s
    ring = (from_d + (to_d - from_d) * g._ease(v), 0.8 * (1 - v)) if 0 <= v < 1 else (0.0, 0.0)
    return g.PinPose(0.0, size, size, min(1.0, size), *ring, True, min(1.0, 0.45 + t / 0.12))


@dataclass(frozen=True)
class Place:
    """Where the words stand: a view, how much wider its first frame opens, on what ("sea", "country": INK on the lit
    country, "plate": the map's own dark plate at the pin), the framing, and its price."""
    view: View
    wider: float
    ground: str
    span: float
    price: float


def calm_places(sketch: Ground, framed: Sequence[tuple[float, Sequence[tuple[float, Sequence[View]]]]], last_s: float,
                wides: Sequence[float]) -> list[Place]:
    """The views whose whole block of words stands on open sea, nearer the lit country's coast than any other's, or
    inside the lit country itself, at every moment of the move, and reads there at PLACE; best first. A name on another
    country's ground is that country's (operator, 2026-12-25: Damascus on Turkey, Aswan on Sudan). `sketch`: the map
    drawn once, on the widest framing; every other framing is a closer look at it. `framed`: (degrees across, (price,
    views) of each setting of the words) of each framing tried."""
    light, dark = (float(light_of(np.array([[c]], np.uint8))[0, 0]) for c in (brand.GOLD_LIGHT, brand.INK))
    lightest, darkest = (light + 0.05) / PLACE - 0.05, (dark + 0.05) * PLACE - 0.05
    whose = sketch.whose()
    moments = (SETTLE_S, 0.0, last_s, SETTLE_S * 0.25, SETTLE_S * 0.5, SETTLE_S * 0.75)
    out = []
    for span, tries in framed:
        pins = [v.pin for _p, tried in tries for v in tried]
        x, foot, head = pins[0][0], max(y for _x, y in pins), min(y for _x, y in pins)
        height = sketch.size[1] + foot - head
        seen_at: dict[float, tuple[Any, Any, Any]] = {}

        def looked(scale: float, x: float = x, foot: float = foot, height: float = height, span: float = span,
                   seen_at: dict[float, tuple[Any, Any, Any]] = seen_at) -> tuple[Any, Any, Any]:
            """Of the frame (and as far under it as the lowest pin brings up): running sums of the pixels that are no
            open sea for the light words, and no lit country for INK; how far the home's ground is, and any other."""
            key = round(scale, 3)
            if key not in seen_at:
                at = (scale * sketch.span / span, (x, foot), height)
                ground = light_of(sketch.strip(*at, sketch.base, Image.Resampling.BICUBIC))
                land = sketch.strip(*at, whose, Image.Resampling.NEAREST)
                sums = [np.pad(np.cumsum(np.cumsum(m, 0, dtype=np.int32), 1), ((1, 0), (1, 0)))
                        for m in ((land != SEA) | (ground > lightest), (land != HOME) | (ground < darkest))]
                far = [cv2.distanceTransform((land != of).astype(np.uint8), cv2.DIST_L2, 3) if (land == of).any()
                       else np.full(land.shape, 1e6, np.float32) for of in (HOME, OTHER)]
                seen_at[key] = (sums[0], sums[1], far)
            return seen_at[key]

        def on(view: View, scale: float, foot: float = foot) -> str:
            """What the words stand on at this scale, "" for nothing whole."""
            b, y = view.title.box, foot - view.pin[1]
            sums = looked(scale)
            h, w = (v - 1 for v in sums[0].shape)
            x0, x1 = (min(w, max(0, round(v * SKETCH))) for v in (b[0] - BLOCK_AIR, b[2] + BLOCK_AIR))
            y0, y1 = (min(h, max(0, round((v + y) * SKETCH))) for v in (b[1] - BLOCK_AIR, b[3] + BLOCK_AIR))
            wrong = [total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0] for total in sums[:2]]
            if not wrong[1]:
                return "country"
            if wrong[0]:
                return ""
            home, other = (float(far[y0:y1, x0:x1].min()) for far in sums[2])
            return "sea" if home <= other or sketch.home is None else ""
        for price, tried in tries:
            for view in tried:
                ground = on(view, 1.0)
                if ground:
                    wide = next((w for w in sorted(wides, reverse=True)
                                 if all(on(view, camera(t, w)) == ground for t in moments)), None)
                    if wide is not None:
                        out.append(Place(view, wide, ground, span, price + GROUND_PRICE[ground]))
    return sorted(out, key=lambda one: one.price)


def plate_box(title: Title, k: float) -> tuple[float, float, float, float]:
    """The plate's own box: the words' with its margin."""
    pad = PLATE_PAD * k
    x0, y0, x1, y1 = title.box
    return x0 - pad, y0 - pad, x1 + pad, y1 + pad * 0.9


def plate_place(view_at: Any, words: tuple[list[str], Any, list[str], Any], x: float, home: Any,
                main: Sequence[float] | None, end: float, width: int, height: int, span: float, whole: bool) -> Place:
    """The words on the map's own dark plate, whose pointer is the pin: centred over it or under it, in the safe box, on
    the side that covers the least of another country, then of the lit one, and leaves the country whole in the frame.
    `view_at`: the map's projection with the pin at a point of the frame."""
    x0, y0, x1, y1 = g.get_text_box(width, height)
    k = min(width, height) / 1080
    pad, head, air = PLATE_PAD * k, g.PIN_HEIGHT * PIN_K * k, PLATE_AIR * k
    box = title_at(*words, 0, 0, "ms").box
    half, tall = (box[2] - box[0]) / 2, box[3]
    middle = min(max(x, x0 + pad + half), x1 - pad - half)
    ideal = (y0 + y1) / 2 if main is None else height * COUNTRY_AT - (main[1] + main[3]) / 2 * width / span
    over = max(y0 + tall + 2 * pad + air + head, min(y1 - pad, ideal))
    under = max(y0 + head, min(y1 - tall - 2 * pad - air, ideal))
    spots = [("on", (y0 + y1) / 2, y0 + pad)] if whole else [
        ("over", over, over - head - air - pad - tall), ("under", under, under + air + pad)]
    out = []
    for name, pin_y, top in spots:
        title = title_at(*words, middle, top, "ms")
        land, lit = g.view_masks(width, height, 0.0, 0.0, 1.0, home, down=4, polar=view_at((x, pin_y)))
        bx0, by0, bx1, by1 = (int(v / 4) for v in plate_box(title, k))
        on_home, on_land = (float(m[by0:by1, bx0:bx1].mean()) for m in (lit, land))
        left_out = main is not None and not in_frame(main, span, x, pin_y, end, width, height)
        out.append(Place(View(f"plate, {name}", title, (x, pin_y)), OPEN_WIDER, "plate", span, PLATE_ON[HOME] * on_home
                         + PLATE_ON[OTHER] * (on_land - on_home) + 3 * (name == "under") + 30 * left_out))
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


def neighbours(rest: Image.Image, view: Any, home: Any, taken: Sequence[Any], pin: tuple[float, float], width: int,
               height: int, k: float) -> list[tuple[str, TextPlate]]:
    """At most NEIGHBOURS neighbours' names, each on its own ground (graphics.close_neighbours), clear of the words, the
    pin, the sea's name and the captions, and only where the bare land reads it."""
    head = g.PIN_HEIGHT * PIN_K * k
    keep = [*taken, (pin[0] - head, pin[1] - head * 1.4, pin[0] + head, pin[1] + head * 0.6),
            (0.0, float(caption_band_top(width, height)), float(width), float(height))]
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
         k: float, on_plate: bool) -> list[Sea]:
    """The sea named: the first of the waters in view that holds its name clear of the words, the pin and the captions
    (graphics.water_labels: whole on its own water). Beside a plate, which stands on a sea and hides some of it, two."""
    head = g.PIN_HEIGHT * PIN_K * k
    x0, y0, x1, y1 = plate_box(title, k) if on_plate else title.box
    # a sea's name keeps WATER_CLEAR from every word (graphics.water_labels); from the plate's clean edge, SEA_PLATE
    side, off = ((SEA_PLATE - g.WATER_CLEAR) * k,) * 2 if on_plate else (0.0, SEA_OFF * k)
    keep = [(x0 - side, y0 - off, x1 + side, y1 + off),
            (pin[0] - head, pin[1] - head * 1.3, pin[0] + head, pin[1] + head * 0.6),
            (0.0, float(caption_band_top(width, height)), float(width), float(height))]
    out = []
    found = g.water_labels(width, height, view.inverse, land, keep, to_frame=view, site=pin)
    for label in found[:2 if on_plate else 1]:
        got = g.water_plate(rest, label)
        if got is not None:
            out.append(Sea(label, got[1], pin))
    return out


def words_read(ground: Ground, view: View, wider: float, on: str, n: int, k: float) -> list[list[float]]:
    """Every row's contrast on the map as drawn (its plate with it): at the first frame, while the view settles, at the
    middle and at the last."""
    out = []
    last_s = (n - 1) / VIDEO_FPS
    for t in (0.0, SETTLE_S / 2, last_s / 2, last_s):
        under = Image.fromarray(ground.frame(camera(t, wider), view.pin).copy())
        light = light_of(np.asarray(draw_plate(under, view.title, k, 1.0) if on == "plate" else under))
        out.append([round(least_contrast(light, box, fills(on == "country")[0 if row < len(view.title.rows) else 1]), 2)
                    for row, box in enumerate(row_boxes(view.title))])
    return out


def _plates(ground: Image.Image, title: Title, ink: bool) -> list[tuple[str, TextPlate]]:
    """The words' plates, with no halo: their ground reads them."""
    name, line = fills(ink)
    out = [("place", plan_text(ground, xy, t, title.font, name, title.anchor, target=0.0)) for t, xy in title.rows]
    return out + [("region", plan_text(ground, xy, t, title.line_font, line, title.anchor, target=0.0))
                  for t, xy in title.line]


def render(place: dict[str, Any], out: Path, width: int, height: int) -> Path | None:
    """The clip for the beat it is on (beat_cues.current: its exact length), or its designed six seconds."""
    kind = geo.place_kind(place)
    if kind == "unknown":
        log.warning("Map: what %r is (a place, a region) is not known; no map.", place.get("label"))
        return None
    plan = beat_cues.current()
    said = plan.place if plan is not None and plan.place else {"name": str(place.get("label") or ""), "level": "site"}
    said = drawable(place, said, width, height)
    with geo.detail_view():
        return _render(*g.resolved_site(place), said, kind, Path(out), width, height)


LEVELS = {"site": "label", "city": "city", "region": "region", "country": "country"}     # narrowest first


def drawable(place: Mapping[str, Any], said: Mapping[str, str], width: int, height: int) -> dict[str, str]:
    """`said` where the display face can draw its name and the frame can hold it, else the place by the next wider of
    its names that they can (a label in another script, or of nine words)."""
    from .font_engine import GlyphRefused
    wider = list(LEVELS)[list(LEVELS).index(said["level"]) + 1:]
    for level, name in ((said["level"], said["name"]), *((v, str(place.get(LEVELS[v]) or "")) for v in wider)):
        try:
            if name.strip():
                set_title(name, "", width, height)
                return {"name": name, "level": level}
        except (g.LayoutError, GlyphRefused):
            log.info("Map: the name %r cannot be drawn; the place is named more widely.", name)
    raise g.refuse_map("map_title_refused", f"no name of {place.get('label')!r} can be drawn")


def as_said(place: Mapping[str, Any], said: Mapping[str, str]) -> dict[str, Any]:
    """The place under the name its beat gives it (beat_cues.place_said): a wider name takes nothing narrower with it
    into the line under it."""
    drop = {"site": (), "city": ("city", "region"), "region": ("city", "region"), "country": ("city", "region")}
    return {**{key: v for key, v in place.items() if key not in drop[said["level"]]}, "label": said["name"]}


def chosen(name: str, line: str, lat: float, lon: float, home: Any, contested: bool, whole: bool, n: int, width: int,
           height: int) -> tuple[Place, Ground, float, float]:
    """(where the words stand, the map drawn for it, the pin's lat, lon): calm ground of their own (calm_places), proved
    on the drawn map, else the plate at the pin. On contested ground, which no country's coast is near to, the plate."""
    k = min(width, height) / 1080
    frame_home = home if home is not None or not contested else geo.ground_at(lon, lat)
    end = camera((n - 1) / VIDEO_FPS)
    span, lat, lon = span_for(lat, lon, frame_home, width, height, home is None and not contested, whole, end)
    near = home_near(lat, lon, frame_home)
    settings = [(FORM_PRICE * f + SIZE_PRICE * (1 - words[1].size / largest), words)
                for f, form in enumerate(fitting_lines(name, line, width, height))
                for sizes in (title_sizes(name, form, width, height),) for largest in (sizes[0][1].size,)
                for words in sizes]
    wides = (1.04, OPEN_COUNTRY) if whole else (1.04, OPEN_COUNTRY, 1.25, OPEN_WIDER)
    main = None if near is None else main_box(near)
    if main is not None and not in_frame(main, span, pin_x(near, span, width), None, end, width, height):
        main = None                         # a country too wide for the frame: no view holds it whole
    framed = []
    shown = lit_share(lat, lon, span, frame_home, width, height)[1] if frame_home is not None else 1.0
    for share, price in FRAMINGS if not contested else ():
        if share < 1 and lit_share(lat, lon, span * share, frame_home, width, height)[1] < min(shown, SHAPE) * 0.9:
            continue                        # a closer look never loses the shape that tells where this is
        across, x = span * share, pin_x(near, span * share, width)
        at = None if main is None else height * COUNTRY_AT - (main[1] + main[3]) / 2 * width / across
        tried = [(price + p, [v for v in views(words, x, width, height, whole, at)
                              if main is None or in_frame(main, across, v.pin[0], v.pin[1], end, width, height)])
                 for p, words in settings]
        if any(vs for _p, vs in tried):
            framed.append((across, tried))
    found: list[Place] = []
    if framed:
        all_pins = [v.pin for _s, tries in framed for _p, vs in tries for v in vs]
        sketch = Ground(lat, lon, max(s for s, _t in framed), home, width, height, all_pins, wides[-1], SKETCH)
        found = calm_places(sketch, framed, (n - 1) / VIDEO_FPS, wides)
    best: Place | None = None
    ground: Ground | None = None
    whole_maps: dict[float, Ground] = {}
    for one in found:                       # each proved, best first, on the map as it is drawn, at its full size
        if one.span not in whole_maps:
            if len(whole_maps) == CLOSE_LOOKS:
                continue
            alike = [other for other in found if other.span == one.span][:24]
            whole_maps[one.span] = Ground(lat, lon, one.span, home, width, height,
                                          list({other.view.pin for other in alike}), max(o.wider for o in alike))
        if one.view.pin in whole_maps[one.span].pins and min(map(min, words_read(
                whole_maps[one.span], one.view, one.wider, one.ground, n, k))) >= brand.TEXT_CONTRAST:
            best, ground = one, whole_maps[one.span]
            break
    if best is None or ground is None:      # no calm ground for them on any view: the map's own plate beside the pin
        words = plate_words(name, line, width, height)
        if words is None:
            raise g.refuse_map("map_title_refused", f"no plate in the frame holds {name!r}")
        x0, _y0, x1, _y1 = g.get_text_box(width, height)
        box = title_at(*words, 0, 0, "ms").box
        side = (box[2] - box[0]) / 2 + PLATE_PAD * k
        x = min(max(pin_x(near, span, width), x0 + side), x1 - side)        # where the plate stands centred over it
        while main is not None and span < WHOLE_MOST * 1.3 and not in_frame(main, span, x, None, end, width, height):
            span *= 1.03
        across = span
        best = plate_place(lambda at: g.PolarProjection(lon, lat, at[0], at[1], width / across), words, x, home, main,
                           end, width, height, span, whole)
        ground = Ground(lat, lon, span, home, width, height, [best.view.pin], best.wider)
    return best, ground, lat, lon


def _render(place: dict[str, Any], home: Any, contested: bool, said: Mapping[str, str], kind: str, out: Path,
            width: int, height: int) -> Path | None:
    k = min(width, height) / 1080
    lat, lon = float(place["lat"]), float(place["lon"])
    whole = said["level"] == "country"          # the line speaks of the country: no site is pointed at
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
    best, ground, lat, lon = chosen(name, line, lat, lon, home, contested, whole, n, width, height)
    title, pin, ink, wider = best.view.title, best.view.pin, best.ground == "country", best.wider
    line = " ".join(t for t, _xy in title.line)
    log.info("Map: the words on %s (%s), the view %.2f degrees across.", best.ground, best.view.name, best.span)

    view = ground.view(pin)
    on_plate = best.ground == "plate"
    rest = Image.fromarray(ground.frame(1.0, pin).copy())
    if on_plate:
        rest = draw_plate(rest, title, k, 1.0)
    reads = words_read(ground, best.view, wider, best.ground, n, k)
    plates = _plates(rest, title, ink)
    land, home_on = g.view_masks(width, height, 0.0, 0.0, 1.0, home, polar=view)
    waters = seas(rest, view, land, title, pin, width, height, k, on_plate)
    words_held = [plate_box(title, k) if on_plate else title.box, *(sea.label.box for sea in waters)]
    beside = [] if home is None else neighbours(rest, view, home, words_held, pin, width, height, k)
    region = extent_mask(ground, place) if kind == "area" and said["level"] in ("site", "region") else None

    def draw(i: int) -> Image.Image:
        t = i / VIDEO_FPS
        scale = camera(t, wider)
        frame = ground.frame(scale, pin)
        if region is not None and t > AREA_IN[0]:
            a = g._ease((t - AREA_IN[0]) / (AREA_IN[1] - AREA_IN[0]))
            cut = ground.frame(scale, pin, region).astype(np.float32)[..., None] / 255.0
            edge = cv2.morphologyEx((cut[..., 0] > 0.5).astype(np.uint8), cv2.MORPH_GRADIENT,
                                    np.ones((5, 5), np.uint8)).astype(np.float32)[..., None]
            tone = np.array(brand.GOLD, np.float32)
            share = np.maximum(cut * 0.45, edge) * a
            frame = (frame * (1 - share) + tone * share).astype(np.uint8)
        before = camera(max(0, i - 1) / VIDEO_FPS, wider)
        after = camera((i + 1) / VIDEO_FPS, wider)
        im = g.shuttered(Image.fromarray(frame), after / before, pin)
        for sea in waters if t > SEA_IN[0] else ():
            sea.draw(im, scale, g._ease((t - SEA_IN[0]) / (SEA_IN[1] - SEA_IN[0])))
        if region is None and not whole:
            im = g._draw_pin(im, pin, PIN_K * k, pin_grown(t))
        if on_plate:
            im = draw_plate(im, title, k, g._ease((t - WORDS_IN[0] + 1 / VIDEO_FPS) / (WORDS_IN[1] - WORDS_IN[0])))
        rows = [(riding(pl, scale, pin), g._ease((t - SEA_IN[0]) / (SEA_IN[1] - SEA_IN[0])), Move())
                for _name, pl in beside if t > SEA_IN[0]]
        for name_, plate in plates:
            t0, t1 = WORDS_IN if name_ == "place" else LINE_IN
            a = g._ease((t - t0 + 1 / VIDEO_FPS) / (t1 - t0))      # on the first frame it has already begun
            rows.append((plate, a, Move(dy=10 * k * (1 - a))))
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
    measured += [(f"water_{sea.label.name}", sea.at(camera((n - 1) / VIDEO_FPS), final)) for sea in waters]
    measured += [(nm, riding(pl, camera((n - 1) / VIDEO_FPS), pin)) for nm, pl in beside]
    g.record_contrast(out, final, measured)
    head = g.PIN_HEIGHT * PIN_K * k
    if region is None and not whole:
        g.record_nontext(out, final, [("marker", g.mark_mask((width, height), lambda d: d.polygon(
            g.pin_outline(pin, PIN_K * k), fill=255)))])
    items = [graphic_timing.item(nm, pl.text, *(WORDS_IN if nm == "place" else LINE_IN)) for nm, pl in plates]
    items += [graphic_timing.item(f"water_{sea.label.name}", sea.label.name, *SEA_IN, ambient=True) for sea in waters]
    items += [graphic_timing.item(nm, pl.text, *SEA_IN, ambient=True) for nm, pl in beside]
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
        "form": "card", "kind": kind, "label": name, "line": line, "words": best.view.name, "ink": ink,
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
        "settled_s": SETTLE_S, "beat_s": round(n / VIDEO_FPS, 3)}, indent=1), encoding="utf-8", newline="\n")
    return made
