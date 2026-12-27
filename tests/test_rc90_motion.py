"""rc90 motion: what moves in an animated graphic glides, keeps its brightness on the way, and runs into its rest.

Every renderer is drawn here for real, lossless (its frames are read as it yields them, nothing is encoded), in 9:16 and
16:9, as designed and with its build at the fastest the composer may play it (graphic_timing.SPEED_MAX). A word is
followed by the ink inside its own resting box: its centroid and spread, its brightness, the steepness of its edges.
None of the checks knows the curve a renderer uses, only what an ease-out looks like when nothing is rounded: each step
is no longer than the one before it, none goes back, and the last one runs into the resting place.

The grounds are flat (a photograph's own detail and drift are not what is measured) and the maps are the synthetic
geography of tests/surface_registry.py, so the module needs no data and no network.
"""
from __future__ import annotations

import copy
import inspect
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from omission_ledger import omission_ledger
from PIL import Image, ImageDraw

from src import brand, graphic_timing, graphics, number_card
from src.moving_text import Mask, Move
from src.typography import get_font, plan_text
from tests import surface_registry as registry

pytestmark = pytest.mark.usefixtures(omission_ledger.__name__)      # the ledger round each test, as make_all opens it
TALL, WIDE = (1080, 1920), (1920, 1080)
SIZES = {"9x16": TALL, "16x9": WIDE}
SPEEDS = (1.0, graphic_timing.SPEED_MAX)
DERINKUYU = {"lat": 38.3735, "lon": 34.7347, "label": "Derinkuyu", "country": "Turkey", "approximate": False}
BACK = 0.1            # px: the most a moving element may go back on a frame
STEP = 0.12           # px: the most a step may be longer than the one before it as an entrance settles
LEVELS = 2.0          # grey levels: outside its two resting values, or back on itself, during a change of colour
KEY = "test-only-fact-record-key-0123456789abcdef"


@dataclass
class Shot:
    """A rendered clip: the luminance of its frames, its measured plates by name, its last frame in colour."""
    frames: np.ndarray
    plates: list[tuple[str, Any]] = field(default_factory=list)
    last: Image.Image | None = None

    def named(self, name: str) -> list[Any]:
        return [p for n, p in self.plates if n == name and not p.empty]


def _shoot(monkeypatch, draw, tmp_path: Path, keep: int = 180) -> Shot:
    """`draw(out)` run with its frames read here: the first `keep` and the last kept."""
    got: list[np.ndarray] = []
    shot = Shot(np.zeros((0, 0, 0)))

    def encode(frames, out, n, width=1080, height=1920):
        for i, frame in enumerate(frames):
            if i < keep or i == n - 1:
                got.append(np.asarray(frame.convert("L")))
            shot.last = frame
        Path(out).write_bytes(b"x")
        return out

    def record(out, frame, plates, rulers=None):
        shot.plates += [(n, p) for n, p in plates if p is not None]
        return {}
    from src import callouts, then_now
    for mod in (graphics, callouts, then_now):
        monkeypatch.setattr(mod, "_encode", encode)
        monkeypatch.setattr(mod, "record_contrast", record)
    draw(tmp_path / "clip.mp4")
    shot.frames = np.stack(got)
    return shot


@pytest.fixture
def flat(monkeypatch):
    """The cards' and timelines' photo grounds held still: what is left moving is the graphic's own."""
    for name in ("_pushed_in", "_card_ground"):
        monkeypatch.setattr(graphics, name, lambda bg, scale: bg.copy())


@pytest.fixture
def world(monkeypatch):
    for target, name, value in registry._synthetic_geo():
        monkeypatch.setattr(target, name, value)


# ------------------------------------------------------------------------------------------------ the measures
def _window(box, size, pad: int):
    h, w = size
    return (slice(max(0, int(box[1]) - pad), min(h, int(box[3]) + pad)),
            slice(max(0, int(box[0]) - pad), min(w, int(box[2]) + pad)))


def _ink(frames: np.ndarray, box, pad: int = 18, ground: np.ndarray | None = None) -> np.ndarray:
    """How far each pixel of the element's window stands off its ground (default: its last frame's median there)."""
    win = _window(box, frames.shape[1:], pad)
    sub = frames[(slice(None), *win)].astype(np.float32)
    base = np.median(sub[-1]) if ground is None else ground[win].astype(np.float32)
    ink = np.abs(sub - base)
    ink[ink < 3] = 0
    return ink


def _present(mass: np.ndarray, out: np.ndarray) -> np.ndarray:
    out[mass < 0.25 * mass[-1]] = np.nan        # under a quarter in, 8-bit steps are the larger part of it
    return out


def _centre(ink: np.ndarray) -> np.ndarray:
    """Each frame's (x, y) ink centroid."""
    mass = np.maximum(ink.sum((1, 2)), 1e-6)
    x, y = np.arange(ink.shape[2]), np.arange(ink.shape[1])
    return _present(mass, np.stack([(ink.sum(1) * x).sum(1) / mass, (ink.sum(2) * y).sum(1) / mass], 1))


def _spread(ink: np.ndarray) -> np.ndarray:
    """Each frame's vertical spread of the ink: how tall the element is drawn, whatever its opacity."""
    rows = ink.sum(2)
    mass = np.maximum(rows.sum(1), 1e-6)
    y = np.arange(rows.shape[1])
    mid = (rows * y).sum(1) / mass
    return _present(mass, np.sqrt((rows * (y - mid[:, None]) ** 2).sum(1) / mass))


def _faults(track: np.ndarray, what: str) -> list[str]:
    """What is wrong with an element's way to its rest: a step back, or a tick (a step longer than the one before it),
    the last step into the resting place among them."""
    way = track[~np.isnan(track)]
    steps = np.diff(way)
    if not len(steps) or np.abs(steps).max() < 0.02:
        return []
    ahead = steps if way[-1] >= way[0] else -steps
    out = []
    if ahead.min() < -BACK:
        out.append(f"{what} goes back {-ahead.min():.2f} px at step {int(ahead.argmin())}")
    longer = np.diff(ahead)
    if longer.max(initial=0.0) > STEP:
        out.append(f"{what} ticks: a step {longer.max():.2f} px longer than the one before, at {int(longer.argmax())}")
    return out


def _core(shot: Shot, p: Any) -> np.ndarray:
    """The brightness of the solid middle of a plate's letters on every frame."""
    import cv2
    solid = cv2.erode((np.asarray(p.glyphs) > 250).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    if not solid.any():
        solid = np.asarray(p.glyphs) > 200
    ys, xs = np.nonzero(solid)
    return shot.frames[:, ys + p.origin[1], xs + p.origin[0]].astype(np.float32).mean(1)


def _outside(level: np.ndarray, a: float, b: float) -> float:
    """How far a change of brightness leaves the range between its two ends."""
    return float(max(0.0, min(a, b) - level.min(), level.max() - max(a, b)))


# ------------------------------------------------------------------------------------------------ number cards
SINGLE = [{"value": "ESTIMATED 144 FEET", "label": "External dome diameter"}]
RANGE = [{"value": "94–104 MILLION YEARS", "label": "Age of carbonatite rocks"}]
PAIR = [{"value": "1,500 YEARS", "label": "Settlement duration"}, {"value": "AROUND 500 BC", "label": "City founded"}]
CARDS = {"single": SINGLE, "range": RANGE, "pair": PAIR}


def _numbers(monkeypatch, tmp_path, cards, size, speed=1.0, keep=180) -> Shot:
    with graphics.built_at(speed, 1.0 + 0.9 * (len(cards) - 1)):
        return _shoot(monkeypatch, lambda out: graphics.render_stat_cards(cards, out, width=size[0], height=size[1]),
                      tmp_path, keep)


def _alone(monkeypatch, tmp_path, cards, speed: float, keep: int) -> list[tuple[Any, Shot]]:
    """The Reel's number card (rc92: src/number_card.py) shot once for each piece of it, that piece alone on the held
    ground: its rows come in one after another on their own clocks, so no window over them all measures one movement."""
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 2.0)            # its arrival is over in the first
    whole = _numbers(monkeypatch, tmp_path, cards, TALL, speed, 1)
    pieces = [q for _n, p in whole.plates for q in getattr(p, "plates", None) or [p]]
    real, out = graphics.draw_set, []
    # a piece drawn alone is not the card the gate reads: its ground stays the one of the whole card (rc99)
    monkeypatch.setattr(number_card, "held_on_the_graded_frame", lambda depth, darker: depth)
    for piece in pieces:
        def only(im, rows, piece=piece):
            return real(im, [r for r in rows if (r[0].text, r[0].box) == (piece.text, piece.box)])
        monkeypatch.setattr(graphics, "draw_set", only)
        out.append((piece, _numbers(monkeypatch, tmp_path, cards, TALL, speed, keep)))
    monkeypatch.setattr(graphics, "draw_set", real)
    return out


@pytest.mark.parametrize("speed", SPEEDS)
@pytest.mark.parametrize("kind", ["single", "range"])
def test_each_piece_of_the_reels_number_rises_once_and_never_ticks(kind, speed, flat, monkeypatch, tmp_path):
    """The rule of the figure's arrival, on the card that replaced it at 9:16: every piece keeps its height, rises to
    its place without a step back or a tick, and does move."""
    faults, moved = [], []
    shots = _alone(monkeypatch, tmp_path, CARDS[kind], speed, 60)
    assert len(shots) >= 3
    for piece, shot in shots:
        track = _ink(shot.frames, piece.box, 40, shot.frames[0])
        faults += _faults(_spread(track), f"{piece.text!r} height") + _faults(_centre(track)[:, 1], f"{piece.text!r} y")
        way = _centre(track)
        moved.append(np.nanmax(way[:, 1]) - np.nanmin(way[:, 1]))
        assert np.nanmax(way[:, 0]) - np.nanmin(way[:, 0]) < BACK, piece.text           # straight up
    assert not faults, faults
    assert min(moved) > 1.0


@pytest.mark.parametrize("speed", SPEEDS)
@pytest.mark.parametrize("kind", ["single", "range"])
def test_a_figure_and_its_unit_arrive_as_one_object(kind, speed, flat, monkeypatch, tmp_path):
    """The figure asked for a whole-pixel font size on each frame, each digit placed alone: it shrank in ticks with its
    digits jostling (up to 1.9 px), a range's right end slid over its unit, and the unit stood still beside both."""
    shot = _numbers(monkeypatch, tmp_path, CARDS[kind], WIDE, speed, 60)
    ground = shot.frames[0]                                                  # nothing is in on the first frame
    digits = [d for n, p in shot.plates if n == "figure" for d in p.plates]
    faults = []
    for n, p in shot.plates:
        track = _ink(shot.frames, p.box, 14, ground)
        faults += _faults(_spread(track), f"{n} {p.text!r} height") if n in ("figure", "unit") else []
        faults += _faults(_centre(track)[:, 1], f"{n} {p.text!r} y")
    assert not faults, faults
    # one transform: the letters keep their places in the group (measured as the columns with ink in the figure's row)
    unit = shot.named("unit")[0]
    box = [min(d.box[0] for d in digits), min(d.box[1] for d in digits), max(d.box[2] for d in digits),
           max(d.box[3] for d in digits)]
    if unit.box[1] < box[3]:                                                 # beside the figure, on its baseline
        box[2] = max(box[2], unit.box[2])
    ink = _ink(shot.frames, box, 24, ground)

    def gaps(frame: np.ndarray) -> np.ndarray:
        full = frame.max(0) / max(1.0, frame.max())
        edge = np.flatnonzero(np.diff((full > 0.5).astype(int)))
        return np.diff(edge)[1::2]
    rest = gaps(ink[-1])
    parted = [g for g in (gaps(f) for f in ink[8:]) if len(g) == len(rest)]
    assert len(parted) > 30 and all((np.abs(g - rest) <= 1.03 * rest * 0.03 + 1.01).all() for g in parted), rest


def test_the_first_card_never_flashes_as_the_second_lands(flat, monkeypatch, tmp_path):
    """The bright plate was drawn see-through under its see-through twin: 75 % of the ground covered at half way, so the
    gold that is meant to stay, and the words, went dark and came back, twice a clip."""
    shot = _numbers(monkeypatch, tmp_path, PAIR, (1920, 1080))
    figure = next(p for n, p in shot.plates if n == "figure")
    for d in figure.plates:
        gold = _core(shot, d)[30:]
        assert np.ptp(gold) <= LEVELS, (d.text, gold.min(), gold.max())
    level = _core(shot, shot.named("label")[0])
    assert level[90] < level[-1] - 20                               # its words do step back
    assert _outside(level[30:], level[90], level[-1]) <= LEVELS
    assert (np.diff(level[32:60]) <= LEVELS).all() and (np.diff(level[130:180]) >= -LEVELS).all()


@pytest.mark.parametrize("kind", sorted(CARDS))
def test_a_number_card_rests_on_its_measured_plates(kind, flat, monkeypatch, tmp_path):
    """The resting pixels are the plates themselves, whatever moved them there."""
    shot = _numbers(monkeypatch, tmp_path, CARDS[kind], TALL, keep=1)
    assert shot.last is not None
    for _n, p in shot.plates:
        again = p.draw(shot.last.copy()).crop(p.box)
        core = np.asarray(shot.last.crop(p.box)).astype(int)
        assert np.abs(np.asarray(again).astype(int) - core).max() <= 128      # an edge pixel laid twice, nothing moved
        assert (np.asarray(again) == core).all(2).mean() > 0.8


def test_a_number_cards_photo_stays_as_sharp_as_it_starts():
    """Resampled bilinearly from the second frame on, the photo behind the numbers went soft in a blink."""
    rng = np.random.default_rng(3)
    small = Image.fromarray(rng.integers(40, 200, (240, 135), dtype=np.uint8))
    photo = small.resize((540, 960), Image.Resampling.BICUBIC).convert("RGB")

    def steep(im):
        a = np.asarray(im.convert("L")).astype(np.float32)
        return float((np.diff(a, axis=0) ** 2).sum() + (np.diff(a, axis=1) ** 2).sum()) ** 0.5
    got = [steep(graphics._card_ground(photo, 1 + 0.03 * i / 179)) / steep(photo) for i in range(0, 60, 6)]
    assert min(got) > 0.95, got


def test_the_arrival_is_one_setting(flat, monkeypatch, tmp_path):
    """STAT_ARRIVAL "fade": every row fades in where it stands."""
    monkeypatch.setattr(graphics, "STAT_ARRIVAL", "fade")
    wide = _numbers(monkeypatch, tmp_path, SINGLE, WIDE, keep=40)
    for p, shot in [*((p, wide) for _n, p in wide.plates), *_alone(monkeypatch, tmp_path, SINGLE, 1.0, 40)]:
        c = _centre(_ink(shot.frames, p.box, 14, shot.frames[0]))
        assert np.ptp(c[~np.isnan(c[:, 0])], axis=0).max() < 0.1, p.text


# ------------------------------------------------------------------------------------------------ timelines
@pytest.mark.parametrize("count,size,speed", [(3, "9x16", 1.0), (3, "9x16", SPEEDS[1]), (5, "9x16", SPEEDS[1]),
                                              (4, "16x9", 1.0), (4, "16x9", SPEEDS[1])])
def test_a_timelines_words_rise_and_step_back_smoothly(count, size, speed, flat, monkeypatch, tmp_path):
    w, h = SIZES[size]
    with graphics.built_at(speed, 4.41):
        shot = _shoot(monkeypatch, lambda out: graphics.render_timeline(registry._timeline_of(count), out, width=w,
                                                                        height=h), tmp_path)
    gold = _core(shot, shot.named("year0")[0])[25:]
    if count < 5:                                                             # the five-date form steps its years back
        assert np.ptp(gold) <= LEVELS, (gold.min(), gold.max())
    level = _core(shot, shot.named("label0")[0])[25:]
    low = float(np.median(np.sort(level)[:10]))
    assert (level < low - LEVELS).sum() == 0
    turns = np.sign(np.diff(level)[np.abs(np.diff(level)) > LEVELS])
    assert (np.abs(np.diff(turns)) > 0).sum() <= 1                            # down once, up once
    last = shot.named(f"year{count - 1}")[0]
    coming = _core(shot, last)
    first = next(i for i, v in enumerate(coming) if v > coming[0] + 3) - 1    # the frame before it starts to show
    ink = _ink(shot.frames[first:], last.box, 15, shot.frames[first])
    faults = _faults(_centre(ink)[:, 1], f"{last.text} y")
    assert not faults, faults


@pytest.mark.parametrize("speed", SPEEDS)
def test_a_faster_build_shortens_the_waits_not_the_entrances(speed):
    """At x2 every entrance ran in half its time (0.23 s), and the figure blinked twice inside 0.7 s."""
    with graphics.built_at(speed, 4.41):
        clock = [graphics.clip_time(i) for i in range(180)]
        sched = graphics.reveal_schedule(3, graphics.CLIP_SECONDS)
        for k in range(3):
            coming = sum(1 for t in clock if 0 < sched.appear(k, t) < 1)
            assert coming >= round(0.3 * graphics.VIDEO_FPS) - 1, (k, coming)
            # it lands when the timing record says (the design clock), whatever the speed
            assert sched.appear(k, sched.at[k] + graphics.REVEAL_APPEAR_S) == 1.0
        # the last event but one lands a moment before everything comes back to full: it does not go dull for that
        assert max(sched.focus(1, t) for t in clock) == 0.0
        assert max(sched.focus(0, t) for t in clock) > 0.9


# ------------------------------------------------------------------------------------------------ one plate at a time
def _ground(size=(700, 260), fill=(20, 32, 36)) -> Image.Image:
    return Image.new("RGB", size, fill)


def _word(text="ZIMBABWE", px=40, fill=None, at=(350, 130)):
    return plan_text(_ground(), at, text, get_font(brand.TEXT_FONT, px, weight=600, role="label"),
                     fill or brand.BONE, "mm")


def _where(im: Image.Image) -> np.ndarray:
    """The centroid of what stands off _ground on `im`."""
    base = np.asarray(_ground(im.size).convert("L"))
    return _centre(_ink(np.asarray(im.convert("L"))[None], (0, 0, *im.size), 0, base))[0]


@pytest.mark.parametrize("shift", [(-15, 13), (-60, 45), (12.4, -7.7)])
def test_a_shifted_plate_moves_its_words_with_its_crop(shift):
    """A map name's copy moved its crop and not its baseline: while it faded in it stood at its resting place, cut."""
    pl = _word()
    rest = _where(pl.draw(_ground()))
    for alpha in (0.5, 0.9, 1.0):
        got = _where(graphics.draw_plate(_ground(), pl.shifted(*shift), alpha))
        assert np.abs(got - rest - np.array(shift)).max() < 0.08, (alpha, got - rest)


@pytest.mark.parametrize("px", [26, 40, 150])
def test_moving_words_keep_their_edges(px):
    """Shifted 1x type loses up to a quarter of its edge contrast at half a pixel, and shimmers as the fraction goes
    round. A move of nothing is the resting pixels, byte for byte."""
    pl = _word("AD 300", px)
    rest = pl.draw(_ground())
    assert graphics.draw_plate(_ground(), pl, 1.0, 0.0).tobytes() == rest.tobytes()

    def steep(im):
        a = np.asarray(im.convert("L")).astype(np.float32)
        return float((np.diff(a, axis=0) ** 2).sum() + (np.diff(a, axis=1) ** 2).sum()) ** 0.5
    got = [steep(pl.draw(_ground(), 1.0, f / 8)) / steep(rest) for f in range(1, 8)]
    assert min(got) > 0.9 and max(got) - min(got) < 0.1, got
    both = steep(pl.draw_moved(_ground(), 1.0, Move(0.5, 0.5))) / steep(rest)     # the worst place there is
    assert both > 0.89, both
    # a hair off its rest it is still the resting glyphs: the hand-over has no step
    near, corner = Mask(pl.glyphs, pl.origin).at(Move(0.005, 0.005))
    full = np.zeros((2, 260, 700), np.uint8)
    for f, m, (x, y) in ((full[0], np.asarray(pl.glyphs), pl.origin), (full[1], near, corner)):
        f[y:y + m.shape[0], x:x + m.shape[1]] = m
    assert np.abs(full[0].astype(int) - full[1]).max() <= 4
    at = [_where(pl.draw(_ground(), 1.0, f / 8))[1] - _where(rest)[1] for f in range(1, 8)]
    assert at == pytest.approx([f / 8 for f in range(1, 8)], abs=0.05)


def test_a_step_back_is_one_plate_between_two_colours():
    bright, dim = _word(fill=brand.BONE), _word(fill=brand.STONE_LT)
    ys, xs = np.nonzero(np.asarray(bright.glyphs) > 250)
    levels = []

    def stepped(back):
        return graphics.draw_set(_ground(), graphics._focused([bright], [dim], 1.0, back))
    for k in range(11):
        im = np.asarray(stepped(k / 10).convert("L")).astype(np.float32)
        levels.append(float(im[ys + bright.origin[1], xs + bright.origin[0]].mean()))
    assert all(b <= a + 0.5 for a, b in zip(levels, levels[1:], strict=False)), levels
    assert stepped(0.0).tobytes() == bright.draw(_ground()).tobytes()
    assert stepped(1.0).tobytes() == dim.draw(_ground()).tobytes()


@pytest.mark.parametrize("shift", [(0, -30), (12, -30), (0.4, -30.3)])
def test_a_shifted_plate_takes_its_held_plate_along(shift):
    from src.typography import LabelBacking
    pl = _word(at=(350, 160))
    pl.backing = LabelBacking((250, 130, 450, 190), (700, 260), 0.9, 8).band(130, 190)      # type: ignore[attr-defined]
    ground = Image.new("RGB", (700, 260), (200, 200, 200))
    rest = np.asarray(pl.draw(ground).convert("L")).astype(int)
    got = np.asarray(graphics.draw_plate(ground.copy(), pl.shifted(*shift), 1.0).convert("L")).astype(int)
    ends = [(np.flatnonzero((a < 150).any(1)).min(), np.flatnonzero((a < 150).any(0)).min()) for a in (rest, got)]
    assert abs(ends[1][0] - ends[0][0] - shift[1]) <= 1 and abs(ends[1][1] - ends[0][1] - shift[0]) <= 1, ends


def test_a_changing_node_is_antialiased():
    """Its ellipse was cut to whole pixels while it grew."""
    im = Image.new("RGB", (80, 80), brand.INK)
    graphics._node(ImageDraw.Draw(im, "RGBA"), 40, 40, 13.4, False, 1.0, 4, brand.INK, still=False)
    a = np.asarray(im.convert("L")).astype(int)
    assert ((a > a.min() + 20) & (a < a.max() - 20)).sum() > 30


def test_two_rows_on_held_plates_show_no_seam_as_they_rise():
    from src.typography import LabelBacking
    white = Image.new("RGB", (300, 200), (230, 230, 230))
    top = LabelBacking((40, 40, 260, 90), white.size, 0.9, 10, corners=(True, True, False, False))
    low = LabelBacking((40, 90, 260, 140), white.size, 0.9, 10, corners=(False, False, True, True))
    for dy in (0.25, 0.5, 0.75):
        im = low.draw(top.draw(white, 0.8, dy), 0.8, dy)
        column = np.asarray(im.convert("L"))[60:120, 150].astype(int)
        assert np.ptp(column) <= 2, (dy, column)
        assert np.asarray(im.convert("L"))[40, 150] not in (230, column[0])     # and it rose by a part of a pixel


# ------------------------------------------------------------------------------------------------ maps
def test_the_pin_lands_in_one_swing():
    """It stood squashed for four frames, then snapped to its full height."""
    heights = [graphics.pin_motion(graphics.MAP_PIN_AT + graphics.PIN_FALL_S + k / graphics.VIDEO_FPS + 1e-9).sy
               for k in range(12)]
    settled = next(i for i in range(12) if all(h == pytest.approx(1.0, abs=1e-6) for h in heights[i:]))
    assert settled >= 5
    assert all(abs(a - b) > 1e-4 for a, b in zip(heights[:settled], heights[1:settled + 1], strict=True)), heights
    assert max(abs(a - b) for a, b in zip(heights, heights[1:], strict=False)) * graphics.PIN_HEIGHT <= 7.5
    # it fades in as it starts to fall: never whole on its first frame
    ground = Image.new("RGB", (300, 400), (120, 120, 120))
    off = [np.abs(np.asarray(graphics._draw_pin(ground.copy(), (150, 300), 1.0, graphics.pin_motion(
        graphics.MAP_PIN_AT + dt))).astype(int) - 120).max() for dt in (0.0, 0.12)]
    assert off[0] < 0.6 * off[1], off


@pytest.mark.parametrize("speed", SPEEDS)
def test_a_target_ring_always_finishes(speed):
    """A third ring started 0.2 s before the camera stopped and was cut there: a blink on the site."""
    with graphics.built_at(speed, 2.95):
        rings = [graphics.target_motion(graphics.clip_time(i), "pin")[2] for i in range(120)]
    assert max(rings) > 0.9
    assert not [(a, b) for a, b in zip(rings, rings[1:], strict=False) if a > 0.12 and b == 0.0]


@pytest.mark.parametrize("size", SIZES)
def test_a_name_the_zoom_carries_is_placed_exactly(size):
    """Its box was rounded edge by edge on each frame: the word shook against its land and stretched."""
    w, h = SIZES[size]
    zooms = [math.exp(math.log(2.2) * graphics._ease_io(i / 66)) for i in range(90)]
    sprite = Image.new("L", (148, 40), 0)
    ImageDraw.Draw(sprite).text((74, 20), "ZAMBIA", font=get_font(brand.TEXT_FONT, 28, weight=600, role="map_label"),
                                fill=255, anchor="mm")
    y1 = graphics.get_text_box(w, h)[3]
    cx, cy = w / 2 + 23.4, min(h / 2 + 31.7, y1 - 90)
    lab = {"name": "Zambia", "box": (cx, cy, cx + 148, cy + 40), "sprite": sprite, "halo": None}
    plan = graphics.map_label_plan([lab], zooms, w, h, w, h)

    def middle(mask: Image.Image) -> tuple[float, float]:
        a = np.asarray(mask).astype(np.float64)
        return ((a.sum(0) * (np.arange(a.shape[1]) + 0.5)).sum() / a.sum(),
                (a.sum(1) * (np.arange(a.shape[0]) + 0.5)).sum() / a.sum())
    gx, gy = middle(sprite)
    off = []
    for z, labs in zip(zooms, plan, strict=True):
        if not labs or z == zooms[-1]:
            break
        x, y = middle(labs[0]["mask"])
        off.append((labs[0]["box"][0] + x - ((cx + gx - w / 2) * z + w / 2),
                    labs[0]["box"][1] + y - ((cy + gy - h / 2) * z + h / 2)))
    assert len(off) > 20
    assert np.abs(np.diff(np.array(off), axis=0)).max() <= 0.1               # against its land, frame to frame


@pytest.mark.parametrize("size", SIZES)
def test_a_locator_rides_its_name_and_names_no_one_twice(size, world, monkeypatch, tmp_path):
    """On a whole render: the home's name on its own land through the zoom, the calm under it, the globe's turn."""
    globes: list[float] = []
    inset = graphics.globe_inset
    monkeypatch.setattr(graphics, "globe_inset", lambda s, lon, *a, **k: globes.append(lon) or inset(s, lon, *a, **k))
    seen: dict[str, Any] = {}
    opening = graphics.opening_name

    def spy(plan, c_plates, cname, c_leader, draw_frame, early, zooms, *a, **k):
        got = opening(plan, c_plates, cname, c_leader, draw_frame, early, zooms, *a, **k)
        seen.update(plan=plan, home=c_plates, moved=dict(early.get("moved") or {}), zooms=list(zooms), record=got)
        return got
    monkeypatch.setattr(graphics, "opening_name", spy)
    w, h = SIZES[size]
    from src import geo                     # a neighbour held in view throughout would leave no name to ride
    some = [c for c in geo.countries() if c["display"] in ("Turkey", "Iran")]
    monkeypatch.setattr(geo, "countries", lambda: some)
    calms: list[tuple[Any, float]] = []                    # each field drawn, with its strength
    calm = graphics.GroundCalm.draw
    monkeypatch.setattr(graphics.GroundCalm, "draw", lambda self, im, alpha=1.0, dy=0: (
        calms.append((self, float(alpha))), calm(self, im, alpha, dy))[1])
    laid: list[tuple[str, tuple[int, int], float, bool]] = []            # each name drawn: at a map point, its rise
    draw = graphics.draw_plate

    def laid_plate(im, plate, alpha=1.0, dy=0.0, **k):
        laid.append((plate.text, plate.origin, float(dy), getattr(plate, "_of", None) is not None))
        return draw(im, plate, alpha, dy, **k)
    monkeypatch.setattr(graphics, "draw_plate", laid_plate)
    blurred: list[bool] = []
    shutter = getattr(graphics, "shuttered", None)
    if shutter is not None:
        def seen_through(im, ratio):
            out = shutter(im, ratio)
            blurred.append(out is not im)
            return out
        monkeypatch.setattr(graphics, "shuttered", seen_through)
    shot = _shoot(monkeypatch, lambda out: graphics.render_locator(DERINKUYU, out, w, h), tmp_path, 90)
    monkeypatch.setattr(graphics, "draw_plate", draw)
    faults = []
    # the fast part of the zoom is seen through the open shutter, on a map with no name in its base
    assert all(lab["mask"] is not None for labs in seen["plan"] for lab in labs)
    if not 5 <= sum(blurred) <= 60:
        faults.append(f"{sum(blurred)} frames of the zoom are blurred")
    # the neighbour that comes in before the stop rides its land until then (in 9:16 it waits for the globe to go)
    iran = {o for text, o, _dy, _moved in laid if text.replace(" ", "") == "IRAN"}
    if size == "16x9" and len(iran) < 2:
        faults.append("the neighbour's name stands still while its land slides under it")
    # the site's own plate rises by parts of a pixel
    if not any(dy % 1 for text, _o, dy, _moved in laid if text == "DERINKUYU"):
        faults.append("the site's name rises a whole pixel at a time")
    # no name shown on the way that another copy shows at rest
    held = {lab["name"].upper() for lab in seen["plan"][-1]}
    rest = {n.removeprefix("neighbour_") for n, _p in shot.plates if n.startswith("neighbour_")}
    twice = {lab["name"].upper() for labs in seen["plan"] for lab in labs if lab["mask"] is not None} & rest - held
    faults += [f"{name} is named twice" for name in sorted(twice)]
    # the globe turns in steps too small to see (it was drawn every tenth of a degree)
    turn = np.diff(np.unique(np.round(globes, 6)))
    if len(turn) > 5 and turn.min() > 0.05:
        faults.append(f"the globe's last step is {turn.min():.3f} degrees")
    assert seen["moved"], seen["record"]
    # the home's name stands where its map point is on every frame of the way, its fade included
    pl, zr = seen["home"][0][1], seen["zooms"][-1]
    cx, cy = (pl.box[0] + pl.box[2]) / 2, (pl.box[1] + pl.box[3]) / 2
    plain = Image.new("RGB", (w, h), (200, 170, 100))
    base = np.asarray(plain.convert("L"))

    def where(im: Image.Image, box) -> np.ndarray:
        win = _window(box, base.shape, 30)
        return _centre(_ink(np.asarray(im.convert("L"))[None], box, 30, base))[0] + (win[1].start, win[0].start)
    bare = copy.copy(pl)
    bare.ground = None
    at_rest = where(graphics.draw_plate(plain.copy(), bare, 1.0), pl.box)
    for i, plates in sorted(seen["moved"].items())[::7]:
        k = seen["zooms"][i] / zr
        want = at_rest + (w / 2 + (cx - w / 2) * k - cx, h / 2 + (cy - h / 2) * k - cy)
        got = where(graphics.draw_plate(plain.copy(), plates[0], 0.8), (0, 0, w, h))
        if not np.abs(got - want).max() <= 0.1:
            faults.append(f"the home's name stands {np.abs(got - want).max():.2f} px off its land on frame {i}")
    # and the calm under it comes in over several frames once it rests, never whole on one
    own = [a for field, a in calms if field is pl.ground][-(len(seen["plan"]) - max(seen["moved"]) - 1):]
    if not own or max(np.diff([0.0, *own])) > 0.2:
        faults.append("the calm behind it comes in at once")
    stop = max(seen["moved"])
    x0, y0, x1, y1 = (int(v) for v in pl.box)
    patch = shot.frames[stop + 1:stop + 12, y0 - 12:y1 + 12, x0 - 12:x1 + 12].astype(np.float32)
    middle = np.median(patch.reshape(len(patch), -1), axis=1)
    if np.abs(np.diff(middle)).max() > 2.0:
        faults.append(f"the ground behind it changes {np.abs(np.diff(middle)).max():.1f} levels on one frame")
    assert not faults, faults


@pytest.mark.parametrize("size", SIZES)
def test_a_name_inside_all_land_leaves_no_black_on_the_map(size):
    """A crop that is all land has no edge to measure a depth from: OpenCV's largest float became NaN in the resampling
    and black bars beside the name (the reviewer's F1, a 16:9 opening's wide field)."""
    w, h = SIZES[size]
    depth = graphics.land_depth(Image.new("L", (220, 90), 255))
    assert np.asarray(depth).max() <= 220 + 90
    glyph = Image.new("L", (148, 40), 0)
    ImageDraw.Draw(glyph).text((74, 20), "UKRAINE", font=get_font(brand.TEXT_FONT, 28, weight=600, role="map_label"),
                               fill=255, anchor="mm")
    for k in (0.62, 1.0, 1.7):                          # under 1: the field is wider than the crop
        cx, cy = w / 2 + 10.3, h / 2 - 7.6
        at = (cx - 74 * k, cy - 20 * k, cx + 74 * k, cy + 20 * k)
        land = ((cx - 110 * k, cy - 45 * k, cx + 110 * k, cy + 45 * k), depth)
        field = graphics.GroundCalm.riding((w, h), glyph, at, brand.MAP_NAME, graphics.ground_reach(w), land)
        assert np.isfinite(field.alpha_mask).all() and field.alpha_mask.min() >= 0 and field.alpha_mask.max() <= 1
        im = Image.new("RGB", (w, h), (60, 56, 48))
        got = np.asarray(field.draw(im)).astype(int)
        assert got.max(2).min() > 20, k


def test_a_distance_to_no_edge_is_finite_and_a_real_one_is_untouched():
    """A home too small for the coarse mask left it empty: its distance overflowed as it was scaled (offshore sites)."""
    import cv2
    assert np.isfinite(graphics.edge_distance(np.ones((40, 60), bool)) * 4).all()
    far = np.ones((192, 108), bool)
    far[0, 0] = False
    assert np.array_equal(graphics.edge_distance(far), cv2.distanceTransform(far.astype(np.uint8), cv2.DIST_L2, 5))


def test_a_fast_zoom_is_seen_through_an_open_shutter():
    im = Image.new("RGB", (400, 700), (0, 0, 0))
    im.paste((255, 255, 255), (0, 0, 60, 700))
    assert graphics.shuttered(im, 1.002).tobytes() == im.tobytes()                       # a slow frame is untouched
    edge = np.asarray(graphics.shuttered(im, 1.2).convert("L"))[350].astype(int)
    part = np.flatnonzero((edge > 10) & (edge < 245))
    assert 5 <= len(part) <= 30 and (np.diff(edge[30:120]) <= 1).all()                   # one soft edge, no copies


def test_a_map_with_a_name_in_its_base_is_not_blurred(world, monkeypatch, tmp_path):
    """A neighbour's name drawn into the base went soft with the coasts (SYRIA on Derinkuyu: a fifth of its edges)."""
    seen: list[Any] = []
    real = graphics.map_label_plan
    monkeypatch.setattr(graphics, "map_label_plan", lambda *a, **k: seen.append(real(*a, **k)) or seen[-1])
    calls: list[float] = []
    shutter = graphics.shuttered
    monkeypatch.setattr(graphics, "shuttered", lambda im, ratio: calls.append(ratio) or shutter(im, ratio))
    _shoot(monkeypatch, lambda out: graphics.render_locator(DERINKUYU, out, *TALL), tmp_path, 1)
    assert any(lab["mask"] is None for labs in seen[-1] for lab in labs)
    assert not calls


def test_a_moving_names_field_is_its_resting_field():
    """The calm that rides with a name is the one drawn at rest where the name stands on whole pixels."""
    glyph = Image.new("L", (90, 30), 0)
    glyph.paste(255, (8, 6, 82, 24))
    at = (200, 150, 290, 180)
    ref = graphics.GroundCalm((600, 400), [(np.asarray(glyph), at[:2])], brand.MAP_NAME, 14)
    full = []
    for g in (ref, graphics.GroundCalm.riding((600, 400), glyph, at, brand.MAP_NAME, 14)):
        f = np.zeros((400, 600), np.float32)
        f[g.box[1]:g.box[3], g.box[0]:g.box[2]] = g.alpha_mask
        full.append(f)
    assert np.abs(full[0] - full[1]).max() <= 0.12


# ------------------------------------------------------------------------------------------------ the other graphics
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("depth", [True, False])
def test_a_scale_drawings_words_stay_crisp_and_its_landmark_stops_once(depth, size, monkeypatch, tmp_path):
    """Its hold resampled every word on every frame (soft, crisp on the last), and a landed landmark dipped 5 px."""
    fact = {"value": 280.0 if depth else 150.0, "unit": "ft", "dimension": "depth" if depth else "height",
            "subject": "Test subject", "approximate": True}
    drops: list[tuple[float, float]] = []
    real = graphics._silhouette

    def spy(d, label, cx, base, h, *a, **k):
        drops.append((base, h))
        return real(d, label, cx, base, h, *a, **k)
    monkeypatch.setattr(graphics, "_silhouette", spy)
    w, h = SIZES[size]
    small = {name: im.resize((im.width // 4, im.height // 4)) for name, im in [
        (r["label"], graphics.landmark_photo(r["label"])) for r in graphics.references()] if im is not None}
    monkeypatch.setattr(graphics, "landmark_photo", small.get)                # its own detail is not what is measured
    shot = _shoot(monkeypatch, lambda out: graphics.render_scale(fact, out, width=w, height=h), tmp_path)
    if depth:
        assert min(tall for _b, tall in drops[-100:]) >= drops[-1][1] - 0.1                 # no squash after it lands
    checked = 0
    for n, p in shot.plates:
        if n.startswith("ruler") or n in ("floor_figure", "block_label"):
            part = shot.frames[(slice(120, None), *_window(p.box, shot.frames.shape[1:], 2))].astype(np.float32)
            steep = (np.diff(part, axis=2) ** 2).sum((1, 2)) ** 0.5
            assert steep.min() >= 0.95 * steep[-1], (n, steep.min() / steep[-1])
            checked += 1
    assert checked


@pytest.mark.parametrize("size", SIZES)
def test_a_sections_labels_dim_without_a_dip(size, monkeypatch, tmp_path):
    w, h = SIZES[size]
    lantern: list[Any] = []                       # nothing else of a section is sampled at a frame box
    sampled = getattr(graphics, "sampled_at", None)
    if sampled is not None:
        monkeypatch.setattr(graphics, "sampled_at", lambda im, box, out, *a, **k: (
            lantern.append(box), sampled(im, box, out, *a, **k))[1])
    shot = _shoot(monkeypatch, lambda out: registry.GRAPHIC_INPUTS["render_cross_section"](None, out, (w, h)), tmp_path)
    for k in range(3):                                            # each level but the deepest steps back
        level = _core(shot, shot.named(f"level{k}_label0")[0])
        after = level[int(level.argmax()):]
        assert after[0] > after[-1] + 10 and after.min() >= after[-1] - LEVELS, (k, after.min(), after[-1])
    # the lantern slides down its line at its exact place (it was pasted at whole pixels)
    middles = [(b[1] + b[3]) / 2 for b in lantern]
    assert len(middles) > 20 and len({round(m % 1, 2) for m in middles}) > 10, middles


def test_a_landmark_photo_rises_by_parts_of_a_pixel():
    """Its size and its place were rounded apart."""
    photo = Image.new("RGBA", (200, 500), (0, 0, 0, 0))
    photo.paste((255, 255, 255, 255), (20, 0, 180, 500))
    takes = "rest" in inspect.signature(graphics._paste_photo).parameters
    share = [graphics._ease(k / 14) for k in range(15)]
    tall = []
    for u in share:
        im = Image.new("RGB", (400, 700), (0, 0, 0))
        graphics._paste_photo(graphics.raster.Draw(im, "RGBA"), photo, 200.0, 650.0, 301.4 * u, brand.STONE_LT,
                              **({"rest": (650.0, 301.4, u)} if takes else {}))
        tall.append(np.asarray(im.convert("L")).astype(np.float64)[:, 200].sum() / 255)
    off = np.diff(tall[5:]) - np.diff([301.4 * u for u in share[5:]])
    assert np.abs(off).max() < 0.25, off


@pytest.mark.parametrize("size", SIZES)
def test_a_routes_arrow_grows_and_its_journey_sets_off_gently(size, world, monkeypatch, tmp_path):
    """The arrow was whole on its first frame, the journey at full speed from its first."""
    sizes: list[float] = []
    ends: list[tuple[float, float]] = []
    arrow, leg = graphics._route_arrow_ss, graphics._leg_paint

    def spy_arrow(d, tip, dirn, px, *a, **k):
        sizes.append(px)
        return arrow(d, tip, dirn, px, *a, **k)

    def spy_leg(part, *a, **k):
        ends.append(part[-1])
        return leg(part, *a, **k)
    w, h = SIZES[size]

    def clock(i: int, fps: float | None = None, real=graphics.clip_time) -> float:
        if i == 0:                                 # the clip's own first frame: what was drawn to plan it is out
            sizes.clear()
            ends.clear()
        return real(i, fps)
    heads: list[tuple[float, float]] = []
    composite = graphics._ss_composite

    def spy_mark(im, box, paint, *a, **k):
        if abs(box[2] - box[0] - 20) < 1e-6 and abs(box[3] - box[1] - 20) < 1e-6:            # the head's own box
            heads.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
        return composite(im, box, paint, *a, **k)
    monkeypatch.setattr(graphics, "_ss_composite", spy_mark)
    monkeypatch.setattr(graphics, "clip_time", clock)
    monkeypatch.setattr(graphics, "_route_arrow_ss", spy_arrow)
    monkeypatch.setattr(graphics, "_leg_paint", spy_leg)
    _shoot(monkeypatch, lambda out: registry.GRAPHIC_INPUTS["render_route"](None, out, (w, h)), tmp_path, 1)
    assert sizes and min(sizes) < 0.6 * max(sizes)
    assert len(heads) > 30                                                      # on the line's end, never beside it
    assert max(min(math.dist(q, e) for e in ends) for q in heads) < 0.01
    steps = [math.dist(a, b) for a, b in zip(ends, ends[1:], strict=False)]
    assert steps[0] < 0.5 * max(steps[:12]), steps[:12]


def _card(kind: str, size, monkeypatch):
    import tests.test_design_cards_2026_11_03 as cards
    import tests.test_freeze_cards_2026_11_04 as frozen
    from src import config, design_cards
    monkeypatch.setattr(config, "FACT_RECORD_KEY", KEY)
    monkeypatch.setattr(config, "QUOTE_CARDS_ENABLED", True)
    return {"chapter": lambda: frozen.chapter_plan(size), "myth": lambda: frozen.plan_myth(size=size),
            "quote": lambda: design_cards.plan_quote_card(cards.quote(), cards.SHEET, *size)}[kind]()


def _card_frames(plan, idx) -> np.ndarray:
    from src import design_cards
    return np.stack([np.asarray(design_cards.frame_at(plan, i, freeze_drift=True).convert("L")) for i in idx])


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", ["chapter", "quote"])
def test_a_design_cards_figure_settles_without_a_notch(kind, size, monkeypatch):
    """Its font size was a whole number on every frame: the top edge came down in notches, the quote mark wavered."""
    plan = _card(kind, SIZES[size], monkeypatch)
    it = next(i for i in plan.meta["_r"]["items"] if i.get("settle"))
    start = int(it["settle"][0] * 30)
    frames = _card_frames(plan, [*range(start, start + 30), plan.frames - 1])
    ink = _ink(frames, it["parts"][0].box, 12, frames[0])
    faults = _faults(_spread(ink), f"{kind} height") + _faults(_centre(ink)[:, 1], f"{kind} y")
    assert not faults, faults


@pytest.mark.parametrize("size", SIZES)
def test_a_myth_steps_back_without_a_dip(size, monkeypatch):
    plan = _card("myth", SIZES[size], monkeypatch)
    it = next(i for i in plan.meta["_r"]["items"] if i["type"] == "plate" and i.get("back") and i.get("twins"))
    at, long = int(it["back"][0] * 30), int(it["back"][1] * 30)
    level = _core(Shot(_card_frames(plan, range(at - 1, at + long + 3))), it["parts"][0])
    assert level[0] > level[-1] + 10 and _outside(level, level[0], level[-1]) <= LEVELS, level


def test_an_end_cards_words_rise_by_parts_of_a_pixel():
    from src import end_card
    assert all(end_card.kicker_rise(a) != int(end_card.kicker_rise(a)) for a in (0.51, 0.77, 0.93))
    src = inspect.getsource(end_card)
    assert "round(share_rise" not in src and "round(follow_rise" not in src and "round(LOOP_LINE_RISE" not in src


def test_a_callouts_words_stay_in_place_on_their_plate(monkeypatch, tmp_path):
    """The plate rode the photo's push at its exact place, its words at a rounded one: they ticked inside it."""
    from src import callouts
    record: dict[str, Any] = {}
    real = callouts.render
    monkeypatch.setattr(callouts, "render", lambda *a, **k: real(*a, **{**k, "record": record}))
    ctx = registry._Ctx(tmp_path)
    still = {}                                                                # the photo under them held still
    monkeypatch.setattr(callouts, "camera_sample", lambda im, size, window, **k: im.copy())
    monkeypatch.setattr(callouts, "spotlight", lambda im, *a, **k: still.setdefault("im", im))
    _shoot(monkeypatch, lambda out: registry._callouts(ctx, TALL), tmp_path, 1)
    checked = 0
    for k in range(len(record["labels"])):
        rows = [f["labels"][k] for f in record["frames"] if (f["labels"] or {}).get(k)]
        rows = [r for r in rows if r["text_a"] >= 1 and r["plate"] >= 1][3:]
        off = np.array([(r["text_at"][0] - r["shift"][0], r["text_at"][1] - r["shift"][1]) for r in rows])
        assert np.ptp(off, axis=0).max() <= 0.1, (k, np.ptp(off, axis=0))
        checked += len(off)
    assert checked > 60


def test_the_divider_of_a_then_and_now_moves_by_parts_of_a_pixel():
    from src import then_now
    exact = {"moving": True} if "moving" in inspect.signature(then_now.draw_divider).parameters else {}
    middle = []
    for pos in (100.0, 100.3, 100.6):
        im = then_now.draw_divider(Image.new("RGB", (400, 300), (60, 60, 60)), pos, **exact)
        bone = np.clip(np.asarray(im.convert("L")).astype(np.float64)[150] - 60, 0, None)
        middle.append((bone * np.arange(400)).sum() / bone.sum())
    assert np.diff(middle) == pytest.approx([0.3, 0.3], abs=0.08)


def test_a_then_and_now_wipe_uses_the_exact_divider(monkeypatch, tmp_path):
    from src import then_now
    seen: list[tuple[float, bool]] = []
    real = then_now.draw_divider

    def spy(im, pos, moving=False):
        seen.append((pos, moving))
        return real(im, pos, moving)
    monkeypatch.setattr(then_now, "draw_divider", spy)
    small: dict[Any, Image.Image] = {}
    monkeypatch.setattr(then_now, "pushed", lambda im, t, size: (
        small.get(id(im)) or small.setdefault(id(im), im.resize(size))).copy())
    _shoot(monkeypatch, lambda out: registry._then_now(registry._Ctx(tmp_path), TALL), tmp_path, 1)
    rest = seen[-1][0]
    slow = [m for (a, m), (b, _m) in zip(seen[1:], seen, strict=False) if 0 < abs(a - b) < 8 and a != rest]
    assert len(slow) >= 3 and all(slow) and not seen[-1][1]
