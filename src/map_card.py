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

import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import beat_cues, brand, geo, graphic_timing
from . import graphics as g
from .brand_system import role_sizes
from .calm_place import calmest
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
SHADE = (0.0, 0.62)     # the light taken down behind the words: none on a dark sea, and at its deepest
SHADE_LUMA = 60.0       # the luma (of 255) the shade brings the brightest ground behind the words to
SMALL_RING = 24         # px: a ring of border smaller than this is not drawn (Baikonur's lease: a stray circle)
THIN_PX = 9             # px: a light line narrower than this is a border or a coast's edge, taken out behind the words
SHADE_SOFT = 62         # px: how softly the light falls back past them; no edge, no box
SHADE_REACH = 22        # px the shade reaches past the words, then as much again to nothing
TITLE_ROWS = 3
TITLE_LEAST = 84        # px: smaller type than this is not tried for a calmer place
SEA_OFF = 70            # px more than its own air the sea's name keeps over and under the words: no line of theirs
# calm_place's unrest for words that lie wholly on: a neighbour's land, the lit country, the sea
ON_NEIGHBOUR, ON_HOME, IN_HOME = 140.0, 60.0, 2.0     # IN_HOME: wholly inside it from the first frame, in ink
ON_A_COAST = 160.0       # and for words half on land and half off it, on an island's or a border's edge
TOUCHES = 14.0          # and for the least touch of a coast or a border
PASSING = 0.03          # of the words' box: land the opening may bring under words that stand at sea
INSIDE = 0.993          # of the words' box in the lit country (its lakes are not)
LAKE_LUMA = 95.0        # of 255: darker than any shadow of the lit country's relief
CALM_ENOUGH = 6.0       # a place this calm is taken at the largest type; else smaller type is tried for a better one
# other framings of the country, as a share of its own, and what each costs the picture (as calm_place counts unrest):
# taken only where it leaves the words so much calmer a place
FRAMINGS = ((1.0, 0.0), (1.2, 10.0), (0.82, 11.0), (0.68, 19.0), (0.56, 26.0))
TITLE_STEP = (84, 54)   # px between two places tried for the words, across and down
LINE_PX = (84, 52)      # px: the line under the name, at the most and at the least
LINE_LEAST = 44         # and for a country's name that has to break between its words
LINE_SHARE = 0.62       # and of the name's own size at the most: the name leads
NEIGHBOURS = 2          # at most this many neighbours named, small, where their ground has room
AIR = 34                # px between the words and the pin
PIN_ASIDE = 0.18        # of the frame's width: the most the pin stands off its middle
WHOLE = 0.90            # of the country in view, where a view of WHOLE_MOST degrees or less holds it
WHOLE_MOST = 30.0
COUNTRY_MOST = 62.0      # the same where the country itself is the place
WHOLE_OPENS = 2.2       # times the locator's own framing, at the most
TINY_HOME = 0.012       # of the frame: a country smaller than this says nothing by its shape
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


@dataclass(frozen=True)
class View:
    """One layout tried: the words' place and the pin's point on the frame."""
    name: str
    title: Title
    pin: tuple[float, float]
    inside: bool = False    # the words stand inside the lit country, dark on its gold
    wider: float = 1.0      # how much wider the first frame shows the view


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
    parts = [p.strip() for p in area.split(",")]
    if contested:
        parts = [p for p in parts if geo.find_country(p) is None and geo.find_country(p, source=True) is None
                 and geo.fold(p) != geo.fold(said)]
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


def fitting_line(name: str, line: str, width: int, height: int) -> str:
    """The form of `line` that stands under the name, else refuse_map with what does not fit."""
    refused: g.LayoutError | None = None
    for form in line_forms(line):
        try:
            set_title(name, form, width, height)
            return form
        except g.LayoutError as e:
            refused = e
    raise refused or g.refuse_map("map_title_refused", f"{name!r} does not fit the frame at any size")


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
    """The words with the first row's cap top at `top`, from `x` ("ls") or up to it ("rs")."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    cap, step = cap_height(font), cap_height(font) * 1.26

    def flush(text: str, face: Any) -> float:
        """The x that sets the row's INK on the margin: a large letter's own side bearing set it in from the line."""
        x0, _t, x1, _b = probe.textbbox((0, 0), text, font=face, anchor=anchor)
        return x - (x0 if anchor == "ls" else x1)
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


def views(words: tuple[list[str], Any, list[str], Any], x: float, width: int, height: int, whole: bool = False
          ) -> list[View]:
    """The places the words may take about a pin at `x`: over it or under it, from the left margin to the right, at
    each height the box leaves them, clear of the pin. `whole`: a country with no pin, its middle in the middle of
    the box and its name anywhere."""
    x0, y0, x1, y1 = g.get_text_box(width, height)
    k = min(width, height) / 1080
    tall = title_at(*words, x0, 0, "ls").box[3]
    head, air = g.PIN_HEIGHT * PIN_K * k, AIR * k
    across, step = TITLE_STEP[0] * k, TITLE_STEP[1] * k
    box = title_at(*words, x0, 0, "ls").box
    wide = box[2] - box[0]
    edges = [("left", x0 + across * j, "ls") for j in range(int(max(0.0, x1 - x0 - wide) / across) + 1)]
    edges.append(("right", float(x1), "rs"))
    # the pin a little under the middle of what the words leave it, over them or under them
    over_pin = y0 + tall + air + head + max(0.0, y1 - y0 - tall - air - head) * 0.50
    under_pin = y0 + head + max(0.0, y1 - y0 - tall - 2 * air - head) * 0.62
    ranges = [("over", over_pin, float(y0), over_pin - head - air - tall),
              ("under", under_pin, under_pin + 2 * air, y1 - tall)]
    if whole:
        ranges = [("on", (y0 + y1) / 2, float(y0), y1 - tall)]
    out = []
    for name, pin_y, lo, hi in ranges:
        for j in range(max(1, int((hi - lo) / step) + 1)):
            for side, edge, anchor in edges:
                out.append(View(f"{name}, {side} {edge:.0f}, {j}", title_at(*words, edge, lo + step * j, anchor),
                                (x, pin_y)))
    return out


def span_for(lat: float, lon: float, home: Any, width: int, height: int, sea: bool, whole: bool = False
             ) -> tuple[float, float, float]:
    """(the resting view's degrees across, lat, lon): the locator's own framing (graphics.locator_span; an island on
    itself, graphics.island_span), the site moved onto its island where the data puts it beside it; opened up to
    WHOLE_MOST (COUNTRY_MOST where the country is the place: `whole`) where that brings WHOLE of the country into view,
    so its shape is the one the viewer knows, else kept: a wider view of a part shows only more of its neighbours. A
    country too small to show (Vatican, Tuvalu) opens until land and sea both tell where it is."""
    span = g.locator_span(lat, lon, home, width, height)
    if not sea and abs(lat) < g.POLAR_REACH:
        island = g.island_span(lat, lon, home, width, height, span)
        if island is not None:
            lat, lon = g.island_site(lat, lon, home, width, height, island)
            span = island
    most = COUNTRY_MOST if whole else min(WHOLE_MOST, span * WHOLE_OPENS)
    ground, own = home_near(lat, lon, home), span
    while ground is not None and span < most and seen(ground, span, pin_x(ground, span, width), width, height) < WHOLE:
        span *= 1.06
    if span >= most > own and not whole:
        span = own

    def shares(across: float) -> tuple[float, float]:
        view = g.PolarProjection(lon, lat, width / 2, height * 0.4, width / across)
        land, lit = g.view_masks(width, height, 0.0, 0.0, 1.0, home, down=16, polar=view)
        return float(land.mean()), float(lit.mean())
    if home is not None and shares(span)[1] < TINY_HOME:
        span = max(span, TINY_OPENS)
        while span < TINY_MOST and not LAND_TELLS[0] <= shares(span)[0] <= LAND_TELLS[1]:
            span *= 1.25
    return span, lat, lon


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


def lies_on(title: Title, rest: tuple[Any, Any], opening: Mapping[float, tuple[Any, Any]], down: int
            ) -> tuple[float, bool, float]:
    """(what the words' box covers, as calm_place counts unrest; whether it is wholly inside the lit country from the
    first frame to the last; the widest opening of `opening` that brings no more land under it than it rests on, else
    the closest): a neighbour's land and a part of the country most, any touch of an edge more, the sea not at all.
    `rest` and each opening: the masks of land and home on that view, at 1/`down`."""
    x0, y0, x1, y1 = (int(v / down) for v in title.box)
    x0, y0, x1, y1 = max(0, x0 - 2), max(0, y0 - 2), x1 + 2, y1 + 2        # a little air: no island touches a letter
    part = (slice(y0, y1 + 1), slice(x0, x1 + 1))
    if float(rest[1][part].mean()) >= INSIDE:
        wide = max((w for w, masks in opening.items() if float(masks[1][part].mean()) >= INSIDE), default=0.0)
        if wide:
            return IN_HOME, True, wide
    lit, ground = float(rest[1][part].mean()), float(rest[0][part].mean())
    edge = max(lit * (1 - lit), ground * (1 - ground))      # a quarter at half and half
    cost = (ground - lit) * ON_NEIGHBOUR + lit * ON_HOME + edge * ON_A_COAST + (TOUCHES if edge > 0.001 else 0.0)
    clear = [w for w, masks in opening.items() if float(masks[0][part].mean()) <= ground + PASSING]
    return cost, False, max(clear, default=min(opening))


def row_boxes(title: Title) -> list[tuple[float, float, float, float]]:
    """The box of each row of the words, its letters' own width."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    rows = [(xy, t, title.font) for t, xy in title.rows] + [(xy, t, title.line_font) for t, xy in title.line]
    return [probe.textbbox(xy, t, font=font, anchor=title.anchor) for xy, t, font in rows]


def lake_under(frames: Sequence[Any], box: Sequence[float]) -> bool:
    """Whether water passes under the words' box on any of the frames: a dark patch in the lit country."""
    x0, y0, x1, y1 = (max(0, int(v)) for v in box)
    return any(float(np.percentile(f[y0:y1, x0:x1] @ np.array([0.2126, 0.7152, 0.0722]), 0.2)) < LAKE_LUMA
               for f in frames)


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
                 pins: Sequence[tuple[float, float]], wider: float = OPEN_WIDER) -> None:
        self.size, self.home = (width, height), home
        self.per = BASE_PER_PX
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


def shade_for(size: tuple[int, int], title: Title, k: float) -> tuple[Any, Any]:
    """(how much of the darkening each pixel takes, where the map's thin lines are taken out): both 0-1, full on each
    row of the words, the first falling away softly past them, the second close about them."""
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))
    rows = [(t, xy, title.font) for t, xy in title.rows] + [(t, xy, title.line_font) for t, xy in title.line]
    boxes = [probe.textbbox(xy, t, font=f, anchor=title.anchor) for t, xy, f in rows]

    def field(reach: float, soft: float) -> Any:
        m = Image.new("L", size, 0)
        d = ImageDraw.Draw(m)
        for x0, y0, x1, y1 in boxes:
            d.rounded_rectangle([x0 - reach, y0 - reach, x1 + reach, y1 + reach], reach, fill=255)
        a = np.asarray(m.filter(ImageFilter.GaussianBlur(soft)), np.float32) / 255.0
        full = min(float(np.percentile(a[int(y0):int(y1), int(x0):int(x1)], 8)) for x0, y0, x1, y1 in boxes)
        return np.clip(a / max(full, 0.2), 0.0, 1.0)[..., None]
    return field(SHADE_REACH * k, SHADE_SOFT * k), field(12 * k, 7 * k)


def shade_depth(frames: Sequence[Any], box: Sequence[float]) -> float:
    """How deep the shade is, one depth for the clip: what the brightest ground that passes behind the words needs."""
    x0, y0, x1, y1 = (int(v) for v in box)
    luma = max(float(np.percentile(f[y0:y1, x0:x1] @ np.array([0.2126, 0.7152, 0.0722]), 92)) for f in frames)
    return min(SHADE[1], max(SHADE[0], 1 - SHADE_LUMA / max(luma, 1.0)))


def shaded(frame: Any, shade: tuple[Any, Any], depth: float) -> Any:
    """The frame behind its words: its light taken down to `depth`, and its borders (every light line under THIN_PX
    wide) taken out close about the letters, so none runs through one; its coasts and colours stay."""
    fall, near = shade
    ys, xs = np.nonzero(near[..., 0] > 0.004)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (THIN_PX, THIN_PX))
    bare = cv2.GaussianBlur(cv2.morphologyEx(frame[y0:y1, x0:x1], cv2.MORPH_OPEN, disc), (0, 0), 1.2)
    frame = frame.astype(np.float32)
    frame[y0:y1, x0:x1] += (bare - frame[y0:y1, x0:x1]) * near[y0:y1, x0:x1]
    return (frame * (1 - fall * depth) + 0.5).astype(np.uint8)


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
class Framing:
    """One view of the country tried: its degrees across, the words' places on it by type size, and what each lies on
    (lies_on), the least of it `cost`."""
    span: float
    views: list[list[View]]
    stands: list[list[tuple[float, bool, float]]]
    cost: float


def framing(sizes: Sequence[tuple[list[str], Any, list[str], Any]], near: Any, lat: float, lon: float, span: float,
            home: Any, width: int, height: int, wides: Sequence[float], whole: bool) -> Framing:
    """The words' places about the site on a view `span` degrees across, judged by the land alone (no map is drawn)."""
    x = pin_x(near, span, width)
    tries = [views(words, x, width, height, whole) for words in sizes]

    def seen_from(p: tuple[float, float], scale: float) -> tuple[Any, Any]:
        return g.view_masks(width, height, 0.0, 0.0, 1.0, home, down=8,
                            polar=g.PolarProjection(lon, lat, *p, width / span * scale))
    masks = {p: (seen_from(p, 1.0), {w: seen_from(p, camera(0.0, w)) for w in wides})
             for p in dict.fromkeys(v.pin for tried in tries for v in tried)}
    stands = [[lies_on(v.title, *masks[v.pin], 8) for v in tried] for tried in tries]
    return Framing(span, tries, stands, min(one[0] for row in stands for one in row))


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
            pl.ground = None          # type: ignore[attr-defined]  # its calmed field would stay behind while the name rides its land
        if all(float(pl.measure(pl.draw(rest)) or 0.0) >= brand.TEXT_CONTRAST for _nm, pl in rows):
            out += rows
    return out


def riding(plate: TextPlate, scale: float, pin: tuple[float, float]) -> TextPlate:
    """A name on the land under it, on a frame of this scale: its size kept, its middle on its own ground."""
    cx, cy = (plate.box[0] + plate.box[2]) / 2, (plate.box[1] + plate.box[3]) / 2
    moved = plate.shifted((cx - pin[0]) * (scale - 1), (cy - pin[1]) * (scale - 1))
    return moved


def one_sea(rest: Image.Image, view: Any, land: Any, title: Title, pin: tuple[float, float], width: int, height: int,
            k: float) -> tuple[Any, Any] | None:
    """The sea named, (label, plate): the first of the waters in view that holds its name clear of the words, the pin
    and the captions (graphics.water_labels: whole on its own water), or None."""
    head = g.PIN_HEIGHT * PIN_K * k
    tx0, ty0, tx1, ty1 = title.box
    keep = [(tx0, ty0 - SEA_OFF * k, tx1, ty1 + SEA_OFF * k),
            (pin[0] - head, pin[1] - head * 1.3, pin[0] + head, pin[1] + head * 0.6),
            (0.0, float(caption_band_top(width, height)), float(width), float(height))]
    for label in g.water_labels(width, height, view.inverse, land, keep, to_frame=view, site=pin)[:1]:
        got = g.water_plate(rest, label)
        if got is not None:
            return label, got[1]
    return None


def _plates(ground: Image.Image, title: Title, ink: bool) -> list[tuple[str, TextPlate]]:
    name, line = (brand.INK, brand.INK) if ink else (brand.BONE, brand.GOLD_LIGHT)
    out = [("place", plan_text(ground, xy, t, title.font, name, title.anchor)) for t, xy in title.rows]
    return out + [("region", plan_text(ground, xy, t, title.line_font, line, title.anchor))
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


def _render(place: dict[str, Any], home: Any, contested: bool, said: Mapping[str, str], kind: str, out: Path,
            width: int, height: int) -> Path | None:
    k = min(width, height) / 1080
    frame_home = home if home is not None or not contested else geo.ground_at(float(place["lon"]), float(place["lat"]))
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
    span, lat, lon = span_for(lat, lon, frame_home, width, height, home is None and not contested, whole)
    name, line = place_lines(as_said(place, said), home, contested)
    line = fitting_line(name, line, width, height)
    near = home_near(lat, lon, frame_home)
    sizes = title_sizes(name, line, width, height)
    wides = (OPEN_COUNTRY,) if whole else (OPEN_COUNTRY, OPEN_WIDER)
    best, least = None, math.inf
    for share, price in FRAMINGS[:1] if whole else FRAMINGS:
        if least <= max(price, CALM_ENOUGH):
            break
        tried_ = framing(sizes, near, lat, lon, span * share, home, width, height, wides, whole)
        if tried_.cost + price < least:
            best, least = tried_, tried_.cost + price
    assert best is not None
    span, tries, costs = best.span, best.views, best.stands
    pins = list(dict.fromkeys(v.pin for tried in tries for v in tried))
    ground = Ground(lat, lon, span, home, width, height, pins, wides[-1])
    # the calmest place: the sea before the country's own ground, both before a neighbour's, none on a coast's edge; in
    # smaller type only where the larger finds no calm
    strips = Image.new("RGB", (width, height * len(pins)))
    down = {p: height * j for j, p in enumerate(pins)}
    for p in pins:
        strips.paste(Image.fromarray(ground.frame(1.0, p)), (0, down[p]))
    # a lake is ground to the land's masks and dark on the map: ink on the country stands where none passes under it
    ends = camera((g.clip_frames() - 1) / VIDEO_FPS, OPEN_COUNTRY)
    lit_views = {p: [ground.frame(s, p) for s in (camera(0.0, OPEN_COUNTRY), 1.0, ends)] for p in pins
                 if any(inside and v.pin == p for tried, stands in zip(tries, costs, strict=True)
                        for v, (_c, inside, _w) in zip(tried, stands, strict=True))}
    chosen: tuple[float, View] | None = None
    for tried, plain in zip(tries, costs, strict=True):
        stands = [(ON_HOME, False, wide) if inside and any(
                      lake_under(lit_views[v.pin], row) for row in row_boxes(v.title)) else (cost, inside, wide)
                  for v, (cost, inside, wide) in zip(tried, plain, strict=True)]
        at, unrest = calmest(strips, [(v.title.box[0], v.title.box[1] + down[v.pin], v.title.box[2],
                                       v.title.box[3] + down[v.pin]) for v in tried],
                             [one[0] for one in stands])
        if chosen is None or unrest[at] < chosen[0] * 0.7:
            chosen = (unrest[at], replace(tried[at], inside=stands[at][1], wider=stands[at][2]))
        if chosen[0] <= CALM_ENOUGH:
            break
    assert chosen is not None
    unrest_at, taken = chosen
    title, pin, ink, wider = taken.title, taken.pin, taken.inside, taken.wider
    log.info("Map: the words %s (unrest %s), the view %.2f degrees across.", taken.name, unrest_at, span)

    view = ground.view(pin)
    shade = shade_for((width, height), title, k)
    passing = [ground.frame(camera(t, wider), pin) for t in (0.0, SETTLE_S / 2, SETTLE_S)]
    depth = 0.0 if ink else shade_depth(passing, title.box)
    rest = Image.fromarray(shaded(ground.frame(1.0, pin), shade, depth))
    plates = _plates(rest, title, ink)
    land, home_on = g.view_masks(width, height, 0.0, 0.0, 1.0, home, polar=view)
    sea = one_sea(rest, view, land, title, pin, width, height, k)
    named = Sea(*sea, pin) if sea else None
    words_held = [title.box, *([sea[0].box] if sea else [])]
    beside = [] if home is None else neighbours(rest, view, home, words_held, pin, width, height, k)
    region = extent_mask(ground, place) if kind == "area" and said["level"] in ("site", "region") else None
    n = g.clip_frames()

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
        im = Image.fromarray(shaded(np.asarray(im), shade, depth))
        if named is not None and t > SEA_IN[0]:
            named.draw(im, scale, g._ease((t - SEA_IN[0]) / (SEA_IN[1] - SEA_IN[0])))
        if region is None and not whole:
            im = g._draw_pin(im, pin, PIN_K * k, pin_grown(t))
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
    if named:
        measured.append((f"water_{named.label.name}", named.at(camera((n - 1) / VIDEO_FPS), final)))
    measured += [(nm, riding(pl, camera((n - 1) / VIDEO_FPS), pin)) for nm, pl in beside]
    g.record_contrast(out, final, measured)
    head = g.PIN_HEIGHT * PIN_K * k
    if region is None and not whole:
        g.record_nontext(out, final, [("marker", g.mark_mask((width, height), lambda d: d.polygon(
            g.pin_outline(pin, PIN_K * k), fill=255)))])
    items = [graphic_timing.item(nm, pl.text, *(WORDS_IN if nm == "place" else LINE_IN)) for nm, pl in plates]
    if named:
        items.append(graphic_timing.item(f"water_{named.label.name}", named.label.name, *SEA_IN, ambient=True))
    items += [graphic_timing.item(nm, pl.text, *SEA_IN, ambient=True) for nm, pl in beside]
    graphic_timing.write(out, "map", items)
    faults = g.water_name_fault(named.label.name, named.label.box, view.inverse, land) if named else ""
    # the names as the independent checker reads them (tests/geo_truth.py): the home's, in the words or why it is not,
    # and every sea's and neighbour's with the points of the ground under it
    said_home = "" if home is None or not any(
        geo._hint_matches(home, part) or part == home.get("full_name") for part in [name, line, *line.split(", ")]
    ) else str(home["display"]).upper()
    checks = [("water", named.label.name.upper(), named.label.box, faults)] if named else []
    checks += [("neighbour", nm.removeprefix("neighbour_"), pl.box, "") for nm, pl in beside]
    Path(str(out) + ".layout.json").write_text(json.dumps({
        "form": "card", "kind": kind, "label": name, "line": line, "words": taken.name, "ink": ink,
        "unrest": unrest_at, "said": dict(said), "anchor": list(pin),
        "anchor_lonlat": [lon, lat], "label_box": list(title.box),
        "marker_box": [pin[0] - head / 3, pin[1] - head, pin[0] + head / 3, pin[1]], "span_close": span,
        "home": None if home is None else str(home.get("display") or ""), "contested": contested,
        "home_share": round(float(home_on.mean()), 3), "water": [named.label.name] if named else [],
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
