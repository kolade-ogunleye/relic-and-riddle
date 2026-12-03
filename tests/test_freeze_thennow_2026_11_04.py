"""Freeze panel 2026-11-04, then-and-now (src/then_now.py): the label's halo is cropped wide enough for its whole
tail (no stepped rectangle on a near-white photo), the glow's outline is rounded where the kicker meets the year,
the NOW marker sits off the divider with every line's first ink on one column, the kicker is tightened onto the
year, ink type on paper, a warm dithered glow, the divider reveals the labels at the exact pixel, symmetric
keylines, and a sweep that arrives moving."""
import hashlib
import sys
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import brand, config, safe_zones, then_now
from src.brand import DATA_FONT, INK
from src.typography import TextPlate, cover_crop, full_halo_pad, get_font


# Freeze cycle 6 (THENNOW round 3): these synthetic one-size pairs are stand-in pairings (tests/conftest.py)
pytestmark = pytest.mark.usefixtures("thennow_stand_ins")

PORTRAIT, LANDSCAPE = (1080, 1920), (1920, 1080)
FPS = config.VIDEO_FPS


# ---------------------------------------------------------------- grounds and a frame grabber
def _flat(path, rgb, size=(1200, 2100)):
    Image.new("RGB", size, rgb).save(path)
    return path


def _gradient(path, lo=214, hi=248, size=(1200, 2100), seed=7):
    """A vertical ramp lo -> hi with 1 LSB TPDF grain, saved losslessly."""
    rng = np.random.default_rng(seed)
    w, h = size
    ramp = np.linspace(lo, hi, h)[:, None, None] * np.ones((1, w, 3))
    grain = rng.random((h, w, 1)) + rng.random((h, w, 1)) - 1.0
    Image.fromarray(np.clip(np.round(ramp + grain), 0, 255).astype(np.uint8), "RGB").save(path)
    return path


def _noise(path, lo, hi, size=(1200, 2100), seed=1):
    rng = np.random.default_rng(seed)
    arr = rng.integers(lo, hi, (size[1] // 12, size[0] // 12, 3), dtype=np.uint8)
    Image.fromarray(arr).resize(size, Image.BICUBIC).save(path)
    return path


def _map_like(path, size=(1200, 2100), seed=4):
    """A light, busy ground: pale paper crossed by dense dark linework (a sea chart, a street map)."""
    rng = np.random.default_rng(seed)
    w, h = size
    arr = np.full((h, w, 3), 236, np.uint8)
    for _ in range(900):
        x, y = rng.integers(0, w), rng.integers(0, h)
        arr[y:y + 3, max(0, x - 40):x + 40] = 70
        arr[max(0, y - 40):y + 40, x:x + 3] = 70
    Image.fromarray(arr).save(path)
    return path


def _render(monkeypatch, tmp_path, old, new, size, keep=(), stop=None, years=(1925, 2019)):
    """Renders the clip without encoding: {"frames": {index: RGB array}, "last": PIL frame, "rows": plates}."""
    got = {"frames": {}}

    def enc(frames, out, n, **k):
        for i, im in enumerate(frames):
            if i in keep:
                got["frames"][i] = np.asarray(im.convert("RGB")).copy()
            got["last"] = im
            if stop is not None and i >= stop:
                break
        return out
    monkeypatch.setattr(then_now, "_encode", enc)
    monkeypatch.setattr(then_now, "record_contrast", lambda clip, frame, rows: got.update(rows=rows))
    got["clip"] = then_now.render(old, years[0], new, years[1], tmp_path / "x.mp4", width=size[0], height=size[1])
    if "rows" not in got:   # stopped early: the plates are still wanted
        got["rows"] = None
    return got


def _rows(monkeypatch, tmp_path, old, new, size, years=(1925, 2019)):
    got = _render(monkeypatch, tmp_path, old, new, size, years=years)
    return dict(got["rows"]), got


def _box8(lum):
    """An 8 x 8 box mean (the glow's dither is one value per 2 x 2 cell, +/-2 codes: a single pixel pair reads it)."""
    import cv2
    return cv2.blur(np.asarray(lum, np.float64), (8, 8))


def _sources(old, new, size):
    """The pair as frame_pair hands it to the renderer: cover-cropped and given the master's photo grade (QF-86)."""
    from src.photo_grade import grade
    big = (round(size[0] * (1 + then_now.PUSH)), round(size[1] * (1 + then_now.PUSH)))
    return grade(cover_crop(old, big)), grade(cover_crop(new, big))


def _lum(a):
    a = np.asarray(a, np.float64)
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def _plates_of(monkeypatch, tmp_path, old, new, size, keep, stop):
    """The grabbed frames and the plates (captured from the planner, since the render stops early). Cycle 0 round 8:
    the planner is typography.plan_label (was then_now._marker_plate)."""
    from src import typography
    plates = {}
    real = typography.plan_label

    def spy(*a, **k):
        ps, rec = real(*a, **k)
        for p in ps:
            plates[p.text] = p             # the last plan of each line is the one drawn
        return ps, rec
    monkeypatch.setattr(typography, "plan_label", spy)
    got = _render(monkeypatch, tmp_path, old, new, size, keep=keep, stop=stop)
    return got, plates


# ---------------------------------------------------------------- S1: the whole halo inside its crop
def test_full_halo_pad_is_the_halo_tail_plus_rounding():
    assert full_halo_pad(36) == 92 and full_halo_pad(31) == 80
    assert full_halo_pad(36) == math.ceil(2.425 * 36) + 4


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE], ids=["9x16", "16x9"])
@pytest.mark.parametrize("text,font,halo_px,track", [
    ("THEN", ("mono", 48), 36, 7.2),
    ("2019", ("Anton", 128), 31, 0),
    ("NOW", ("mono", 40), 36, 6.0),
    ("1888", ("Anton", 112), 31, 0),
])
def test_the_halo_has_faded_out_at_its_crop_edge(size, text, font, halo_px, track):
    f = get_font(DATA_FONT, font[1], weight=600) if font[0] == "mono" else get_font("Anton", font[1])
    xy = (size[0] // 2 - 100, size[1] // 2 - 60)
    p = TextPlate(text, f, brand.BONE, xy, "lt", track, 0, INK, halo_px, False, size, halo_pad=full_halo_pad(halo_px))
    h, w = p.glyphs.shape
    assert p.origin[0] > 0 and p.origin[1] > 0 and p.origin[0] + w < size[0] and p.origin[1] + h < size[1]
    a = np.asarray(p.halo_mask)
    assert max(a[0].max(), a[-1].max(), a[:, 0].max(), a[:, -1].max()) <= 1
    # the default crop (halo_px + 16) still cuts it: the defect this fixes
    q = TextPlate(text, f, brand.BONE, xy, "lt", track, 0, INK, halo_px, False, size)
    b = np.asarray(q.halo_mask)
    assert max(b[0].max(), b[:, 0].max()) >= 5


def test_a_plate_without_halo_pad_is_byte_identical_to_before():
    """Recorded from the code before the change (HEAD 5fdb5dc typography.py, loaded side by side: the same origin,
    box, crop, halo mask and composite). Pinned to raqm (operator decision 2026-11-05) per platform: Linux raqm and
    Windows raqm (Pillow 12.3.0, FriBiDi 1.0.18) both draw its ink 1 px wider than BASIC layout did."""
    from PIL import features
    assert features.check("raqm"), "Pillow raqm layout is unavailable (FriBiDi missing): measured pins are raqm's"
    box, shape, sha = HALO_DEFAULT_PINS["win32" if sys.platform == "win32" else "linux"]
    f = get_font("Anton", 128)
    p = TextPlate("1925", f, brand.BONE, (84, 392), "lt", 0, 0, INK, 31, False, PORTRAIT)
    assert p.origin == (38, 345) and p.box == box
    assert p.glyphs.shape == shape
    assert hashlib.sha256(p.halo_mask.tobytes()).hexdigest()[:16] == sha
    # and the halo alpha is still truncated, not rounded, on the default path
    base = Image.new("RGBA", p.halo_mask.size, (250, 250, 250, 255))
    out = np.asarray(p._layer(base, 0.5))[..., 0].astype(int)
    v = np.asarray(p.halo_mask).astype(int)
    want = np.round(250 - (250 - INK[0]) * (v * 0.5).astype(int) / 255).astype(int)
    glyphless = np.asarray(p.full) == 0
    assert np.abs(out - want)[glyphless].max() <= 1


HALO_DEFAULT_SHA = "50a9763159c699fa"   # sha256 prefix of the halo mask under BASIC layout (no longer pinned)
# raqm per platform: (box, glyph crop shape, halo-mask sha256 prefix). Linux raqm (CI with libfribidi0, and the cloud
# container: Pillow 12.3.0, raqm 0.10.5) measures exactly what Windows raqm does; the earlier Linux pin (314 / 323 /
# 50a97631) was BASIC layout's, measured before CI had FriBiDi.
HALO_DEFAULT_PINS = {"linux": ((85, 392, 315, 504), (206, 324), "64873fb3a147fc06"),
                     "win32": ((85, 392, 315, 504), (206, 324), "64873fb3a147fc06")}


GROUNDS = {
    "paper": lambda p: _flat(p, (0xF3, 0xEF, 0xE6)),
    "white": lambda p: _flat(p, (0xFA, 0xFA, 0xFA)),
    "ramp": lambda p: _gradient(p),
}


def _perimeter_contribution(plate, frame):
    """How much drawing `plate` again changes `frame`'s luminance on its crop's outer two rows and columns: the
    step its crop leaves where it ends."""
    before = _lum(np.asarray(frame.convert("RGB")))
    after = _lum(np.asarray(plate.draw(frame).convert("RGB")))
    x0, y0 = plate.origin
    h, w = plate.glyphs.shape
    d = np.abs(after - before)[y0:y0 + h, x0:x0 + w]
    return max(d[:2].max(), d[-2:].max(), d[:, :2].max(), d[:, -2:].max())


# ---------------------------------------------------------------- S2: a rounded glow outline
BOXES = [(83, 330, 200, 364), (80, 402, 310, 512)]


def _iso_radius(m, level, corner, within=40):
    """The radius of the circle fitted (least squares) to the mask's `level` iso-line points within `within` px
    of `corner`."""
    above = m >= level
    edge = above ^ np.roll(above, 1, axis=0) | above ^ np.roll(above, 1, axis=1)
    ys, xs = np.nonzero(edge)
    keep = np.hypot(xs - corner[0], ys - corner[1]) <= within
    x, y = xs[keep].astype(float), ys[keep].astype(float)
    a = np.column_stack([x, y, np.ones_like(x)])
    c, *_ = np.linalg.lstsq(a, x * x + y * y, rcond=None)
    cx, cy = c[0] / 2, c[1] / 2
    return math.sqrt(c[2] + cx * cx + cy * cy)


# ---------------------------------------------------------------- S3 / S4: placement and the lock-up
def _line_boxes(which, year, size):
    w, h = size
    key = "landscape" if w > h else "portrait"
    kf, yf = then_now.kicker_font(key), then_now.year_font(key)      # round 8: the system kicker, the figure face
    word = then_now.kicker_word(which, year)
    kxy, fxy, anchor = then_now.marker_lines(which, year, w, h, word=word)
    k = TextPlate(word, kf, brand.BONE, kxy, anchor, then_now.kicker_track(key), 0, INK, 0, False, size)
    y = TextPlate(str(year), yf, brand.BONE, fxy, anchor, 0, 0, INK, 0, False, size)
    return k.box, y.box


def test_the_916_now_kicker_sits_96_px_below_the_divider():
    split = then_now._split_at(*PORTRAIT)
    k, _ = _line_boxes("now", 2019, PORTRAIT)
    assert k[1] - split >= 96 and abs(k[1] - (split + then_now.NOW_DROP)) <= 1
    # round 8: the glow is retired; its plate (kicker size x plate.label_pad) ends short of the divider
    from src.brand_system import tok
    assert then_now.NOW_DROP >= tok("plate.label_pad") * then_now.kicker_px()["portrait"] + then_now.DIVIDER_W


@pytest.mark.parametrize("year", [1908, 2019, 868, 1125])
def test_every_left_set_line_starts_on_one_ink_column(year):
    # round 8: left-set, the kicker's lead rule (the system kicker's dash) and the year start on one column
    def rule_x(which, size):
        w, h = size
        key = "landscape" if w > h else "portrait"
        word = then_now.kicker_word(which, year)
        kxy, _, anchor = then_now.marker_lines(which, year, w, h, word=word)
        return then_now.marker_rule(kxy, word, key, anchor)[0]
    _, ty = _line_boxes("then", year, PORTRAIT)
    _, ny = _line_boxes("now", year, PORTRAIT)
    tk, nk = rule_x("then", PORTRAIT), rule_x("now", PORTRAIT)
    assert abs(tk - ty[0]) <= 1 and abs(nk - ny[0]) <= 1 and abs(tk - nk) <= 1
    _, ly = _line_boxes("now", year, LANDSCAPE)                  # 16:9 NOW is left-set too
    assert abs(rule_x("now", LANDSCAPE) - ly[0]) <= 1
    rk, ry = _line_boxes("then", year, LANDSCAPE)                # 16:9 THEN is set right: it ends on its x
    assert abs(rk[2] - ry[2]) <= 1                               # round 2 (T9c): right-bearing compensation


# round 8: the 9:16 kicker is the ladder's 40 px text-face kicker (cap 28), so the year's YEAR_OFFSET lock-up
# leaves a 23-25 px ink gap (it was 27-29 under the 48 px mono kicker)
@pytest.mark.parametrize("size,gap", [(PORTRAIT, (21, 26)), (LANDSCAPE, (23, 25))], ids=["9x16", "16x9"])
def test_the_kicker_sits_tight_on_the_year(tmp_path, monkeypatch, size, gap):
    assert then_now.YEAR_OFFSET == pytest.approx(1.30)
    rows, _ = _rows(monkeypatch, tmp_path, _noise(tmp_path / "a.png", 60, 240, seed=2),
                    _noise(tmp_path / "b.png", 60, 240, seed=3), size, years=(2008, 2019))
    for w in ("then", "now"):
        k, y = rows[f"{w}_kicker"].box, rows[f"{w}_year"].box
        assert gap[0] <= y[1] - k[3] <= gap[1], (w, k, y)
        assert k[3] < y[1]
    if size == PORTRAIT:
        b = rows["then_year"].box                                  # the widest year fits the column, any side
        # lane A cycle 1: a centred column is a candidate too (retired with the place search, layout c8 r8), so the year sits left-set,
        # right-set or centred on its column, always inside the graphics box (checked below)
        side = then_now.last_meta["side"]["then"]["side"]        # cycle 6 (T2a): each marker's own place
        if side.startswith("centre:"):
            assert abs((b[0] + b[2]) / 2 - int(side.split(":")[1])) <= 2
        else:
            assert (84 <= b[0] and b[2] <= 440) or (600 <= b[0] and b[2] <= 870)
        x0, y0, x1, y1 = safe_zones.graphics_box(*size)
        for name, p in rows.items():
            assert p.box[0] >= x0 and p.box[1] >= y0 and p.box[2] <= x1 and p.box[3] <= y1, name


# ---------------------------------------------------------------- S5: ink type on paper


def test_one_pale_photo_and_one_dark_one_take_ink_and_bone(tmp_path, monkeypatch):
    """Round 2 (T1): ink type is per marker. The pale photo's marker is ink; the dark one's kicker is bone, not
    gold, so the pair reads as two neutrals."""
    rows, _ = _rows(monkeypatch, tmp_path, _flat(tmp_path / "old.png", (0xF3, 0xEF, 0xE6)),
                    _noise(tmp_path / "new.png", 40, 70), PORTRAIT)
    # round 8 (rules2 R1, lander ruling 2: the set rule; as test_thennow_paper's pair): the pair is ONE set on one
    # step. The dark marker may not take INK type, so neither does the pair: both markers draw in one fill each, the
    # system's colour (kicker and year gold, ruling 3); THEN ink beside NOW gold was the R1 regression itself
    assert rows["then_kicker"].fill == rows["now_kicker"].fill == tuple(brand.GOLD)
    assert rows["then_year"].fill == rows["now_year"].fill == tuple(brand.GOLD)


# ---------------------------------------------------------------- S6: a warm, dithered glow


# ---------------------------------------------------------------- S7: the divider reveals the labels
def _dark_pair(tmp_path, size):
    s = (2100, 1200) if size[0] > size[1] else (1200, 2100)
    return _flat(tmp_path / "a.png", (52, 48, 44), s), _flat(tmp_path / "b.png", (40, 44, 50), s)


# ---------------------------------------------------------------- S8: symmetric keylines
def _runs_across(line):
    """(bone run length, ink run before, ink run after) across the divider on a 1-D strip of RGB pixels."""
    bone = np.all(line == np.asarray(brand.BONE), axis=1)
    idx = np.flatnonzero(bone)
    ground = line[0]
    darker = np.any(line != ground, axis=1) & ~bone
    lo, hi = idx.min(), idx.max()
    before = 0
    while darker[lo - 1 - before]:
        before += 1
    after = 0
    while darker[hi + 1 + after]:
        after += 1
    return lo, hi, before, after


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE], ids=["9x16", "16x9"])
@pytest.mark.parametrize("pos", [400, 768, 960, 1500])
def test_the_divider_is_five_bone_pixels_between_two_equal_keylines(size, pos):
    a = Image.new("RGB", size, (150, 140, 130))
    im = np.asarray(then_now.compose(a, a.copy(), pos))
    line = im[size[1] // 2, :] if size[0] > size[1] else im[:, size[0] // 2]
    lo, hi, before, after = _runs_across(line)
    assert (lo, hi) == (pos - 2, pos + 2) and hi - lo + 1 == 5
    assert before == after == 2
    assert tuple(line[pos - 4]) == tuple(line[pos + 4])            # the same keyline colour on both sides


# ---------------------------------------------------------------- S9: the sweep arrives moving
def test_the_sweep_is_one_landing():
    """Changed pin, freeze cycle 6 (THENNOW T1, ruling 2026-11-27): WIPE (then / to_far / hold_far / settle) is
    retired for one eased wipe; it starts at rest (ease_in_out from 0) and lands at rest, the split then held."""
    assert not hasattr(then_now, "WIPE")
    w, h = PORTRAIT
    t0, t1 = then_now.wipe_window(w, h)
    first = then_now.divider_at(t0, w, h) - then_now.divider_at(t0 + 1 / FPS, w, h)
    assert 0 < first <= 5                                          # it starts from rest, eased
    assert then_now.divider_at(t1, w, h) == pytest.approx(then_now._split_at(w, h))
    assert then_now.CLIP_SECONDS - t1 >= 2.0


# ================================================================ freeze panel round 2 (T1-T10)
RUNS = Path(__file__).resolve().parents[1] / "output"
REAL = {   # the catalogue's real inputs (docs/reviews/freeze-panel-2026-11-04/fixtures): photo pairs and their years
    "pantheon": ("run_roman_self_healing_concrete_1793163918", "then_0.jpg", 1934, "now_0_1.jpg", 2018),
    "colossi": ("run_singing_colossi_of_memnon_1792952878", "then_0.jpg", 1876, "now_0_1.jpg", 2011),
    # the labelled stress cases: the brightest real photos (rejected candidates), years from the fact sheets
    "odessa": ("run_odessa_catacombs_1792970549", "then_2.jpg", 1941, "now_0_4.jpg", 1942),
    "golgumbaz": ("run_gol_gumbaz_whispering_gallery_1793278143", "then_2.jpg", 1656, "now_2_0.jpg", 1937),
    # review round 3: the reviewer's line-art stress case (the run's own candidates; years from its fact sheet)
    "aswan": ("run_unfinished_obelisk_aswan_1792985912", "then_2.jpg", 1922, "now_0_0.jpg", 2005),
}
# fix round 1 (framing only, not in the gate table): the reviewer's busy case (review3/busy_aswan), an archive
# negative scan with a black film rebate inside its white print margin (the run's own then_0 / now_0_1; years from
# its fact sheet)
REAL_FRAMING = {"aswan_rebate": ("run_unfinished_obelisk_aswan_1792985912", "then_0.jpg", 1922, "now_0_1.jpg", 2005)}


def _real(name):
    run, old, oy, new, ny = REAL.get(name) or REAL_FRAMING[name]
    g = RUNS / run / "graphics"
    if not (g / old).exists() or not (g / new).exists():
        pytest.skip(f"real run inputs not on this machine: {g}")
    return g / old, oy, g / new, ny


def _plan_only(monkeypatch, tmp_path, old, oy, new, ny, size):
    """then_now.render() up to its first frame (plates and last_meta are planned before any frame)."""
    _render(monkeypatch, tmp_path, old, new, size, keep=(), stop=0, years=(oy, ny))
    return dict(then_now.last_meta)


# ---------------------------------------------------------------- T1: the per-marker paper gate
BOX = [(60, 60, 240, 140)]
FULL = (0, 0, 300, 200)


# ---------------------------------------------------------------- review round 3: no ink type on line art
def _line_art(dark_rows: int):
    """A white diagram ground with `dark_rows` thin black rules across the padded box (36..164 x 36..264): low edge
    density and a bright mean / p10, as Aswan's diagram measured, so only the dark-structure test can tell."""
    a = np.full((200, 300, 3), 250, np.uint8)
    for k in range(dark_rows):
        a[40 + 4 * k, 36:264] = 20
    return Image.fromarray(a)


# Fix round 2: the dark share is read under the lines (PAPER_DARK_PAD), so the line-art tests set their rules under
# a marker whose ink box is the old padded box (36..264 x 36..164); the shares and expected results are unchanged.
LINE_BOX = [(36, 36, 264, 164)]


EXPECTED_GATE = {  # the spec's T1(a) list: where the paper gate fires, with 9:16 Colossi THEN re-measured after T7
    ("pantheon", "9x16"): set(), ("pantheon", "16x9"): set(),
    # Review round 3, re-measured after T7 as the spec asks: the 9:16 shared window (zoom 1.25) brings the far
    # statue's head into THEN's alone-frame padded box (0.027), but none of it is under the lines (0.000): fix round 2
    # (operator 2026-11-04, dark share under the lines) makes 9:16 Colossi THEN ink again (round 3 had set()).
    ("colossi", "9x16"): {"then"}, ("colossi", "16x9"): {"then"},
    ("odessa", "9x16"): {"now"}, ("odessa", "16x9"): set(),
    # Review round 3 (line art): Gol Gumbaz THEN is a printed map (dark share 0.031-0.040 under the marker) and its
    # 16:9 LATER sits on the mausoleum's dark edge (0.068); neither is paper now (was {"then"} and {"then", "now"}).
    ("golgumbaz", "9x16"): set(), ("golgumbaz", "16x9"): set(),
    # Fix round 2 (operator 2026-11-04, no grey cloud worse than HEAD): 9:16 Aswan THEN on white sky is ink as at
    # HEAD (dark under the lines 0.016 / 0.003; round 3 had set()). Its diagram NOW stays refused (0.090).
    ("aswan", "9x16"): {"then"}, ("aswan", "16x9"): set(),
}
# Where ink is drawn: the gate's markers whose ink lines plan >= INK_TARGET (7.0, T1b).
EXPECTED_INK = dict(EXPECTED_GATE)
REAL_CASES = [(n, s) for n in REAL for s in ("9x16", "16x9")]


# ---------------------------------------------------------------- T2: one halo per pair, a tight glow


# ---------------------------------------------------------------- T3: a float glow, a coarse dither, its own encode


def test_the_clip_is_x264_grain_tuned_bt709_limited(tmp_path):
    import inspect
    import json as _json
    import subprocess
    frames = [Image.new("RGB", (64, 64), (200, 180, 160)) for _ in range(3)]
    out = then_now._encode(iter(frames), tmp_path / "c.mp4", 3, width=64, height=64)
    probe = _json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)],
                                       capture_output=True, text=True, check=True).stdout)["streams"][0]
    assert probe["codec_name"] == "h264" and probe["pix_fmt"] == "yuv420p"
    assert probe.get("color_space") == "bt709" and probe.get("color_primaries") == "bt709"
    assert probe.get("color_transfer") == "bt709" and probe.get("color_range") == "tv"
    assert (tmp_path / "c.jpg").exists()
    assert '"-preset", "slow", "-crf", "16", "-tune", "grain"' in inspect.getsource(then_now._encode)


# ---------------------------------------------------------------- T4: one landing and a linear push
@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE], ids=["9x16", "16x9"])
def test_the_divider_lands_once(size):
    """Changed pin, freeze cycle 6 (THENNOW T1, lander ruling 2026-11-27; panel 7 MO2 8.0, 'a non-monotonic
    reveal'): T4's landing went past the split to 384 px, held 0.25 s and settled back (one change of direction).
    Now: THEN alone for its marker's reading time, one ease_in_out travel to the split, no change of direction,
    no frame past the split, every step within motion.wipe_step (T4(c)/(d)'s 30 px)."""
    w, h = size
    edge, split = max(size), then_now._split_at(w, h)
    t0, t1 = then_now.wipe_window(w, h)
    assert t0 >= 1.2                                                           # at least the old THEN hold
    assert all(then_now.divider_at(t, w, h) == edge for t in np.arange(0, t0, 0.01))
    assert then_now.divider_at(t1, w, h) == pytest.approx(split) and then_now.divider_at(5.9, w, h) == split
    pos = [then_now.divider_at(i / FPS, w, h) for i in range(180)]
    steps = np.diff(pos)
    assert all(s <= 1e-9 for s in steps) and min(pos) == pytest.approx(split)   # one direction, never past
    # T4(c)/(d)'s 30 px, now the token (review round 1, D6, ruling 2026-11-27: 36 so the split reads both markers)
    from src.brand_system import tok
    assert np.abs(steps).max() <= tok("motion.wipe_step") + 1e-6


def test_the_push_is_linear():
    assert then_now.push_at(1.2) - 1 >= 0.0079 and then_now.push_at(then_now.CLIP_SECONDS) == pytest.approx(1.04)
    z = [then_now.push_at(i / FPS) for i in range(180)]
    d = np.diff(z)
    assert np.abs(d - d[0]).max() <= 1e-9


# ---------------------------------------------------------------- T5: the lock-up is never cut


# ---------------------------------------------------------------- T6: a 180-degree shutter on the seam
def test_the_seam_ramp_and_the_divider_energy():
    for pos, dpos in ((900.0, -100.0), (700.0, 22.0), (500.0, -9.0)):
        m = then_now.seam_weights(1920, pos, dpos).astype(float)
        xs = np.arange(1920) + 0.5
        order = np.argsort(m, kind="stable")
        width = abs(np.interp(0.9, m[order], xs[order]) - np.interp(0.1, m[order], xs[order]))
        assert width >= 0.4 * abs(dpos) - 0.5
        fb, fk = then_now.divider_profile(1920, pos, dpos)
        energy = fb.sum() + fk.sum() * then_now.KEYLINE_ALPHA / 255
        static = then_now.DIVIDER_W + 2 * then_now.KEYLINE_W * then_now.KEYLINE_ALPHA / 255
        assert energy == pytest.approx(static, rel=0.05)


def test_slow_frames_are_byte_identical_with_the_blur_off(tmp_path, monkeypatch):
    old, new = _noise(tmp_path / "a.png", 40, 220, seed=11), _noise(tmp_path / "b.png", 40, 220, seed=12)
    keep = tuple(range(110))
    on = _render(monkeypatch, tmp_path, old, new, PORTRAIT, keep=keep, stop=109)["frames"]
    monkeypatch.setattr(then_now, "MOTION_BLUR", False)
    off = _render(monkeypatch, tmp_path, old, new, PORTRAIT, keep=keep, stop=109)["frames"]
    pos = [then_now.divider_at(i / FPS, *PORTRAIT) for i in range(110)]
    fast = [i for i in range(1, 110) if abs(pos[i] - pos[i - 1]) > then_now.BLUR_MIN_STEP]
    assert fast
    for i in range(110):
        if i not in fast:
            assert np.array_equal(on[i], off[i]), i
    assert any(not np.array_equal(on[i], off[i]) for i in fast)


# ---------------------------------------------------------------- T7: scan borders and the 9:16 window
def test_scan_trims_take_a_mount_and_keep_a_sky():
    rng = np.random.default_rng(2)
    a = rng.integers(40, 200, (1000, 1400, 3), dtype=np.uint8)
    a[:, :30] = 230                               # a flat cream mount down the left edge
    a[:120, 30:] = 120                            # a flat sky filling the top band: the picture, kept
    t = then_now.scan_trims(Image.fromarray(a))
    assert t == (30, 0, 0, 0)


def test_a_registered_pair_keeps_one_window(tmp_path, monkeypatch):
    # Changed pin, freeze cycle 6 (THENNOW round 3, R4, lander ruling 2026-11-27): a registered pair is drawn only on
    # a window that keeps the picture's central half; there is no fallback window. This 4:3 picture holds 0.42 of its
    # width at 9:16 even unzoomed: unfit for 9:16, recorded (it was drawn on a zoomed window round the subject's top).
    monkeypatch.setattr(then_now, "is_registered", lambda a, b: tuple(a) == tuple(b))   # a real registration test
    rng = np.random.default_rng(3)
    a = np.full((3000, 4000, 3), 225, np.uint8)
    a[900:] = rng.integers(30, 200, (2100, 4000, 3), dtype=np.uint8)         # an empty sky over a busy lower 70%
    Image.fromarray(a).save(tmp_path / "o.png")
    Image.fromarray(a).save(tmp_path / "n.png")
    x, y, info = then_now.frame_pair(tmp_path / "o.png", tmp_path / "n.png", *PORTRAIT)
    assert info["registered"] is True and "central half" in info["unfit"]
    assert np.array_equal(np.asarray(x), np.asarray(y))                        # one window, both photos (T7b)
    with pytest.raises(then_now.Unfit):
        then_now.render(tmp_path / "o.png", 1925, tmp_path / "n.png", 2019, tmp_path / "x.mp4", *PORTRAIT)

def test_the_real_colossi_framing(tmp_path):
    old, oy, new, ny = _real("colossi")
    a, b, info = then_now.frame_pair(old, new, *LANDSCAPE)
    assert info["trims_px"]["old"][0] > 0 and info["trims_px"]["old"][1] > 0
    frame = np.asarray(then_now.pushed(a, then_now.CLIP_SECONDS, LANDSCAPE))
    y = _lum(frame)
    interior = y[:, 200:1700].mean()
    strip = y[:, 0:16]
    assert strip.std() >= 6 or abs(strip.mean() - interior) <= 12             # T7(d): no flat mount strip
    _, _, p = then_now.frame_pair(old, new, *PORTRAIT)
    assert p["gate"] == "THEN pane empty" and p["subject_top_share"] == pytest.approx(0.23, abs=0.02)
    # Review round 3 (T7a): the soft 1876 print never reaches edge density 0.06, so the subject-top window with
    # the most THEN structure is taken (it was the centred crop, the pane two-thirds sky).
    assert p["window"].startswith("shared (most THEN structure") and 1.0 < p["zoom"] <= p["z_max"]
    assert 0.12 <= p["subject_row_share"] <= 0.15
    assert p["then_pane_edge_after"] >= then_now.FRAME_BEST_GAIN * p["then_pane_edge"]
    assert p["now_pane_edge_after"] >= then_now.FRAME_EDGE_MIN and p["source_px_per_frame_px"] >= 0.8   # T7(c)


@pytest.mark.parametrize("name", ["pantheon", "odessa"])
def test_framings_without_border_or_empty_pane_are_unchanged(name):
    """T7(e). Review round 3: Odessa now_0_4 (a map on white) lost 126-169 px of its own white margin to the trim;
    a border the colour of the picture's own ground is kept now, so its framing is the plain cover crop again."""
    old, oy, new, ny = _real(name)
    for size in (PORTRAIT, LANDSCAPE):
        a, b, info = then_now.frame_pair(old, new, *size)
        big = (round(size[0] * 1.04), round(size[1] * 1.04))
        assert info["trim_share"] == [0, 0, 0, 0] and "gate" not in info
        assert np.array_equal(np.asarray(a), np.asarray(cover_crop(old, big).convert("RGB")))
        assert np.array_equal(np.asarray(b), np.asarray(cover_crop(new, big).convert("RGB")))


def test_a_white_margin_that_is_the_pictures_ground_is_kept():
    rng = np.random.default_rng(5)
    a = np.full((1000, 1400, 3), 252, np.uint8)            # a map on white: the margin is the sheet's own ground
    a[300:700, 400:1000] = rng.integers(40, 200, (400, 600, 3), dtype=np.uint8)
    assert then_now.scan_trims(Image.fromarray(a)) == (0, 0, 0, 0)


def test_the_gol_gumbaz_map_loses_only_its_paper_margin():
    """Review round 3 (T7e against T7(1)): Gol Gumbaz then_2's 17 px left and top are blank paper outside the
    map's printed frame, a print margin unlike the map inside it (4-21 % of the interior matches it), so T7(1)
    trims it; the builder keeps that and records it (T7(e) assumed no trim here)."""
    old, oy, new, ny = _real("golgumbaz")
    assert then_now.scan_trims(then_now._load_clean(old)) == (17, 17, 0, 0)


# ---------------------------------------------------------------- T7 fix round 1: a border nested in a border
def _rebate_lines(y, n=40):
    """Per edge (top, bottom, left, right): how many of the frame's outer `n` lines are flat black film rebate
    (std under 1 Y, mean under 14 Y: the reviewer's 'Y about 11, std 0.4' rows)."""
    def flat(lines):
        return sum(1 for v in lines if v.std() < 1.0 and v.mean() < 14)
    return flat(y[:n]), flat(y[-n:]), flat(y[:, :n].T), flat(y[:, -n:].T)


def test_the_real_aswan_rebate_comes_off(monkeypatch):
    """Review round 3 blocker: Aswan then_0 (a 5168 x 3866 negative scan) lost its white margin (147, 54, 130, 59)
    but kept the black film rebate inside it, with its '8075' handwriting down the left. Measured here: the rebate's
    inner edges are at 369 / 190 / 442 / 210 px (the picture starts at a step of 60+ Y left and top, the propeller's
    black on the right, the shadow's Y 17 against the rebate's 12 at the bottom). The nested pass takes it all, to
    within 12 px, and leaves no flat black line at any edge of either format's frame, at rest or pushed."""
    old, oy, new, ny = _real("aswan_rebate")
    im = then_now._load_clean(old)
    assert then_now._trim_pass(im)[0] == [147, 54, 130, 59]                    # the outer margin, as before
    t = then_now.scan_trims(im)
    for got, edge in zip(t, (369, 190, 442, 210)):
        assert edge - 12 <= got <= edge + 12, (t, edge)
    for size in (PORTRAIT, LANDSCAPE):
        a, b, info = then_now.frame_pair(old, new, *size)
        assert info["trims_px"]["old"] == list(t) and info["trims_px"]["new"] == [0, 0, 0, 0]
        for when in (0.0, then_now.CLIP_SECONDS):
            y = _lum(np.asarray(then_now.pushed(a, when, size)))
            assert _rebate_lines(y) == (0, 0, 0, 0), (size, when)
    monkeypatch.setattr(then_now, "TRIM_PASSES", 1)                            # one pass: the defect the review saw
    a, b, info = then_now.frame_pair(old, new, *PORTRAIT)
    y = _lum(np.asarray(then_now.pushed(a, 0.0, PORTRAIT)))
    assert _rebate_lines(y)[0] > 0 and _rebate_lines(y)[1] > 0


@pytest.mark.parametrize("name", ["pantheon", "colossi", "odessa", "golgumbaz", "aswan"])
def test_the_nested_pass_leaves_single_borders_alone(name):
    """The nested pass reads only inside a side the first pass trimmed, only lines flatter than film base, and only
    a level unlike the outer border's: on every other real input the trims are the single pass's (on the 182 run
    photos on this machine, only Aswan then_0 changed)."""
    old, oy, new, ny = _real(name)
    for path in (old, new):
        im = then_now._load_clean(path)
        assert list(then_now.scan_trims(im)) == then_now._trim_pass(im)[0], path


def test_a_rebate_with_handwriting_inside_a_white_margin_comes_off():
    rng = np.random.default_rng(8)
    a = rng.integers(60, 200, (1200, 1600, 3), dtype=np.uint8)              # the picture
    a[:, :110] = 12                                                           # a black film rebate down the left ...
    a[300:700, 30:80] = np.where(rng.random((400, 50, 1)) < 0.3, 230, 12)    # ... with white handwriting on it
    a[:, :40] = 252                                                           # inside a white print margin
    t = then_now.scan_trims(Image.fromarray(a))
    assert then_now._trim_pass(Image.fromarray(a))[0][0] == 40               # one pass: the margin only
    assert t[0] == 110 and t[1:] == (0, 0, 0)


def test_more_of_the_outer_border_level_is_not_a_nested_border():
    """A flat band the colour of the mount just inside it is the picture (a pale sky under a cream mount): the
    nested pass takes only a level unlike the outer border's (more than TRIM_GAP from it). The same band in black,
    a film rebate's level, does come off."""
    rng = np.random.default_rng(9)

    def ground(level):
        a = rng.integers(40, 200, (1000, 1400, 3), dtype=np.uint8)
        a[:30] = 236                                # a cream mount along the top
        a[46:76] = level                            # a flat band inside it, after 16 textured rows
        return Image.fromarray(a)
    pale = ground(234)
    assert then_now._trim_pass(pale)[0][1] == 30 and then_now.scan_trims(pale)[1] == 30
    black = ground(12)
    assert then_now._trim_pass(black)[0][1] == 30 and then_now.scan_trims(black)[1] == 76


# ---------------------------------------------------------------- T7 fix round 3: a sky split by noisy lines
def test_the_real_aswan_sky_is_not_a_mount(monkeypatch):
    """Fix round 3 blocker (step2 review2/aswan916_then_crop_before_left_after_right.png): Aswan then_2's top band
    is white sky (249.6-251.4 Y, std 1.3-6.2) read as four flat runs split by single noisy lines; the trim took the
    first three as a 'mount' and cut 203 px of real sky, dropping 9:16 THEN 1922 onto the rock ridge (19.0 -> 9.1:1).
    Runs of one level split by a line or two are one field now; the scanner edges right and bottom still come off."""
    old, oy, new, ny = _real("aswan")
    im = then_now._load_clean(old)
    assert then_now.scan_trims(im) == (0, 0, 19, 11)
    monkeypatch.setattr(then_now, "TRIM_JOIN_GAP", -1)                        # the round-2 read: the defect
    assert then_now.scan_trims(im) == (0, 203, 19, 11)


def test_a_real_mount_edge_into_a_sky_still_comes_off():
    """The join is only for a line or two inside one level: Colossi then_0's top mount (229.7 Y) meets its
    albumen sky (225.1 Y) over a 7-line edge, so its 132 px still come off (T7(d)), as do the other sides."""
    old, oy, new, ny = _real("colossi")
    assert then_now.scan_trims(then_now._load_clean(old)) == (96, 132, 167, 138)


# ---------------------------------------------------------------- T8: LATER for an older "recent" photo
def test_the_recent_kicker_reads_now_or_later(monkeypatch):
    monkeypatch.setattr(then_now, "_utc_year", lambda: 2026)
    assert then_now.kicker_word("now", 2011) == "NOW" and then_now.kicker_word("now", 2001) == "NOW"
    assert then_now.kicker_word("now", 2000) == "LATER" and then_now.kicker_word("now", 1942) == "LATER"
    assert then_now.kicker_word("then", 1876) == "THEN"


@pytest.mark.parametrize("years,word", [((1876, 2011), "NOW"), ((1656, 1937), "LATER"), ((1941, 1942), "LATER")])
def test_render_draws_now_or_later(tmp_path, monkeypatch, years, word):
    monkeypatch.setattr(then_now, "_utc_year", lambda: 2026)
    old, new = _dark_pair(tmp_path, LANDSCAPE)
    got, plates = _plates_of(monkeypatch, tmp_path, old, new, LANDSCAPE, keep=(), stop=0)
    meta = _plan_only(monkeypatch, tmp_path, old, years[0], new, years[1], LANDSCAPE)
    assert meta["kicker"] == {"then": "THEN", "now": word}


def test_the_16x9_later_kicker_lines_up_with_its_year():
    k, y = _line_boxes("now", 1937, LANDSCAPE)
    kxy, _, anchor = then_now.marker_lines("now", 1937, *LANDSCAPE, word="LATER")
    assert abs(then_now.marker_rule(kxy, "LATER", "landscape", anchor)[0] - y[0]) <= 1   # round 8: the rule leads
    assert int(LANDSCAPE[0] * 0.92) - k[2] >= 64                               # clear of title-safe's right edge


# ---------------------------------------------------------------- T9: the 16:9 kicker
def typography_cap(font):
    from src.typography import cap_height
    return cap_height(font)


def _drawn_cap(text, font, track=0.0):

    from src.typography import _draw_tracked
    im = Image.new("L", (900, 300), 0)
    _draw_tracked(ImageDraw.Draw(im), (40, 200), text, font, 255, "ls", track)
    return 200 - im.getbbox()[1]


# ---------------------------------------------------------------- T10: the 9:16 markers' side
def _half_busy(path, busy_left, size=(1200, 2100), seed=9):
    rng = np.random.default_rng(seed)
    w, h = size
    a = np.full((h, w, 3), 70, np.uint8)
    noise = rng.integers(0, 255, (h, w // 2, 3), dtype=np.uint8)
    if busy_left:
        a[:, :w // 2] = noise
    else:
        a[:, w // 2:] = noise
    Image.fromarray(a).save(path)
    return path


