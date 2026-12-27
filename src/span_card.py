"""
src/span_card.py
================
The Reel's span of time (rc92, graphics redesign release C): two dates said together, one bar between them.

The first date stands at the bar's head and comes in on its word; the bar grows down while the voice goes on to the
second; the second date lands at its foot on its own word, and with it the one gold statement: how long that is ("About
1,000 YEARS"), reckoned from the two signed dates (figures.elapsed: no year zero, rounded to what the dates support) and
recorded with its working. The dates and their labels are bone. The photograph is the ground, its light taken down
behind the words as a number's is (number_card).

Only a beat that says both dates gets one (beat_cues.plan); the designed clip keeps the timeline of every date.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
from PIL import Image, ImageDraw

from . import beat_cues, brand, graphic_timing, raster
from . import graphics as g
from . import number_card as nc
from .art_direction import push_in
from .calm_place import calmest
from .config import VIDEO_FPS
from .moving_text import Move
from .typography import cap_height, fit_text, plan_text

log = logging.getLogger(__name__)

DATE_PX = (128, 84)        # px: a date, at the most and at the least
LABEL_PX = (50, 44)
INTERVAL_CAP = 150         # px: the interval's digits, larger than a date's
BAR_W, BAR_CASE = 14, 4    # px: the bar, and the dark casing that carries it on a bright photograph
NODE_R = 15
COLUMN = 62                # px from the bar's middle to the words
AIR = (56, 84)             # px between the interval and the words over and under it: under labels, under dates alone
LABEL_AIR = 24


def _date(event: Mapping[str, Any]) -> str:
    return g.year_text(int(event["year"]), False).upper()


def render(events: Sequence[Mapping[str, Any]], out: Path, photo: Path | None, width: int, height: int) -> Path | None:
    """The span between `events` (two, oldest first), for the beat it is on (beat_cues.current: two starts)."""
    plan = beat_cues.current()
    if plan is None or len(plan.starts) != 2 or len(events) != 2:
        raise g.LayoutError("time span declined: it needs a beat that says its two dates")
    x0, top, x1, bottom = g.get_text_box(width, height)
    xt, room = x0 + NODE_R + COLUMN, x1 - x0 - NODE_R - COLUMN
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    dates = [_date(e) for e in events]
    circa = [bool(e.get("approximate")) for e in events]
    f_circa = nc.get_font(brand.TEXT_FONT, nc.WORD_PX[1], weight=700, role="label")
    lead = [probe.textlength(f"{g.CIRCA} ", font=f_circa) if c else 0.0 for c in circa]
    f_date = next(f for f in (g.figure_font(px) for px in range(DATE_PX[0], DATE_PX[1] - 1, -4))
                  if all(probe.textlength(d, font=f) + w <= room for d, w in zip(dates, lead, strict=True))
                  or f.size <= DATE_PX[1])
    labels = [fit_text(probe, " " if plan.brief else str(e.get("label") or " "), cast(str, brand.TEXT_FONT),
                       LABEL_PX[0], room, 2, LABEL_PX[1], weight=700, quiet=True, role="label")[:2] for e in events]
    gap = g.gap_text(dict(events[0]), dict(events[1])).removesuffix(" LATER")
    words = nc.statement_of(gap, "") if gap else None
    rows, tall, _px = nc.set_statement(words, room, INTERVAL_CAP) if words else ([], 0.0, 0.0)
    cap = cap_height(f_date)

    # one column: date, label, interval, date, label; every height from the first date's cap top
    y, spots = 0.0, []                      # (kind, text, font, fill, x, baseline)
    nodes = []
    for k, (date, (lines, f_label)) in enumerate(zip(dates, labels, strict=True)):
        y += cap
        nodes.append(y - cap / 2)
        if circa[k]:
            spots.append((k, g.CIRCA, f_circa, brand.BONE, xt, y))
        spots.append((k, date, f_date, brand.BONE, xt + lead[k], y))
        for j, line in enumerate(lines):
            y += cap_height(f_label) + LABEL_AIR if j == 0 else f_label.size * 1.22
            spots.append((k, line, f_label, brand.BONE, xt, y))
        if k == 0:
            y += AIR[1 if plan.brief else 0]
            spots += [(2, p.text, p.font, p.fill, xt + p.x, y + p.y) for r in rows for p in r]
            y += tall + AIR[1 if plan.brief else 0]
    total = y + 12
    bare = nc._photo(photo, width, height)
    wide = max(probe.textbbox((x, 0), t, font=f, anchor="ls")[2] for _k, t, f, _c, x, _y in spots)
    places = [max(top, (top + bottom - total) / 2), float(top), max(float(top), bottom - total)]
    at, unrest = calmest(bare, [(x0, p, wide, p + total) for p in places])
    y0 = round(places[at])
    boxes = [(x, y0 + b - cap_height(f), probe.textbbox((x, 0), t, font=f, anchor="ls")[2], y0 + b)
             for _k, t, f, _c, x, b in spots]
    shade = nc.soft_shade((width, height), boxes)
    seconds, n = g.clip_seconds(), g.clip_frames()
    end = np.asarray(g._card_ground(bare, push_in((n - 1) / VIDEO_FPS, seconds)), np.float32)
    bright = Image.fromarray(end.astype(np.uint8))
    plates = [(k, plan_text(bright, (x, y0 + b), t, f, c, "ls", target=0.0)) for k, t, f, c, x, b in spots]
    depth, ground, low = nc.light_for(end, shade, [p for _k, p in plates])
    log.info("Time span: %s to %s, set at y %d (unrest %s), the photograph darkened %.2f (least contrast %.2f).",
             *dates, y0, unrest, depth, low)
    first, second = (g.entrance_span(s, g.FIGURE_SETTLE) for s in plan.starts)
    bar_x, bar_top, bar_foot = x0 + NODE_R, y0 + nodes[0], y0 + nodes[1]

    def bar(im: Image.Image, t: float) -> None:
        a = g._ease((t - first[0]) / (first[1] - first[0]))
        if a <= 0:
            return
        grown = g.ease_in_out((t - first[1]) / max(0.2, second[0] - first[1]))
        foot = bar_top + (bar_foot - bar_top) * grown
        d = raster.Draw(im, "RGBA")
        for w, colour in ((BAR_W + 2 * BAR_CASE, brand.INK), (BAR_W, brand.GOLD)):
            d.rectangle([bar_x - w / 2, bar_top, bar_x + w / 2, foot], fill=(*colour, round(255 * a)))
        for y_, on in ((bar_top, a), (bar_foot, g._ease((t - second[0]) / (second[1] - second[0])))):
            for r, colour in ((NODE_R + BAR_CASE, brand.INK), (NODE_R, brand.BONE)):
                if on > 0:
                    d.ellipse([bar_x - r * on, y_ - r * on, bar_x + r * on, y_ + r * on], fill=(*colour, 255))
    last: list[Image.Image] = []

    def draw(i: int) -> Image.Image:
        t = i / VIDEO_FPS
        im = g._card_ground(bare, push_in(t, seconds))
        a = [g._ease((t - b) / (e - b)) for b, e in (first, second, second)]
        if a[0] > 0:
            im = nc.darkened(np.asarray(im, np.float32), shade, depth * a[0])
            bar(im, t)
            im = g.draw_set(im, [(p, a[k], Move(dy=nc.RISE * (1 - a[k]))) for k, p in plates])
        return im

    def joined() -> list[tuple[str, Any]]:      # as the gate reads them (record_contrast)
        rows_out: list[tuple[str, Any]] = []
        for name, k in (("year0", 0), ("year1", 1)):
            own = [p for j, p in plates if j == k]
            head = 2 if circa[k] else 1
            rows_out.append((name, g._JoinedPlate(own[:head], ground, " ".join(p.text for p in own[:head]))))
            rows_out += [(f"label{k}", p) for p in own[head:]]
        if words:
            total_plate = g._JoinedPlate([p for j, p in plates if j == 2], ground, gap)
            rows_out.append(("gap1", g.derive_gap(total_plate, dict(events[0]), dict(events[1]))))
        return rows_out

    def darker(to: float) -> float:
        nonlocal depth, ground
        if to != depth:
            depth, ground = to, nc.read_at(end, shade, [p for _k, p in plates], to, nc.HALO_MOST)[0]
        return nc.least_as_graded(out, draw(n - 1), joined())
    nc.held_on_the_graded_frame(depth, darker)

    def frames():
        for i in g.frame_numbers(n):
            im = draw(i)
            if i == n - 1:
                last.append(im.copy())
            yield im
    made = g._encode(frames(), out, n, width=width, height=height)
    if made and last:
        rows_out = joined()
        g.record_contrast(out, last[0], rows_out)
        g.record_layout(out, {"kind": "span", "shade": round(depth, 2), "place": ("middle", "top", "foot")[at],
                              "date_px": f_date.size, "label_px": [f.size for _l, f in labels], "interval": gap})
        spans = {"year0": first, "label0": first}
        graphic_timing.write(out, "timeline", [graphic_timing.item(nm, p.text, *spans.get(nm, second))
                                               for nm, p in rows_out])
    return cast("Path | None", made)
