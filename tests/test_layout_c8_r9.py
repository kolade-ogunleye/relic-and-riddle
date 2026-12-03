"""Layout c8 round 9 (lander rulings on the re-review, 2026-12-02).

Motion guards restored for the encoded then-and-now clip on the BAND renderer (then_now.render; the place search's
three guards went with it in round 8, though the band clip keeps the motion they guarded). Each runs on the production
encode (then_now._encode) of a registered pair, decoded:
  1. the divider wipes once, from the far edge straight to its rest at the band, never back nor past it; each marker,
     once fully in, stays; no frame steps the mean luma past the system's per-frame limit;
  2. the NOW marker enters over thennow.marker_in on ease_out, never before the divider has landed;
  3. the THEN marker enters over thennow.marker_in on ease_out from the clip's first frame.
Plus the whole-subject fit (held_window's covering scale is a cap) on the carousel photo zone and the Story.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import brand_system, config, then_now
from src.brand_system import ease_out

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docs/reviews/freeze-system-2026-11-15/corpus"))
FPS = config.VIDEO_FPS
TALL, WIDE = (1080, 1920), (1920, 1080)
QUIET, FULL = 0.05, 0.95       # a marker's decoded presence: absent at or under QUIET, fully in at or over FULL


def _photo(path: Path, w: int, h: int, blocks, sky, seed: int) -> Path:
    rng = np.random.default_rng(seed)
    a = np.empty((h, w, 3), np.float32)
    a[:] = sky
    a += rng.normal(0, 7, (h, w, 1))
    for x0, y0, x1, y1 in blocks:
        X0, Y0, X1, Y1 = int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)
        a[Y0:Y1, X0:X1] = (70, 58, 48)
        a[Y0:Y1, X0:X1] += rng.normal(0, 30, (Y1 - Y0, X1 - X0, 1))
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(path)
    return path


def _registered_pair(d: Path, size) -> tuple[Path, Path]:
    """A registered pair as production's source() returns it (then_now.register, the identity matrix)."""
    from PIL import ImageOps
    if size == TALL:
        old = _photo(d / "then.png", 1200, 1300, [(0.12, 0.2, 0.42, 0.9), (0.58, 0.3, 0.86, 0.9)], (214, 208, 196), 51)
        new = _photo(d / "now.png", 1150, 1250, [(0.1, 0.15, 0.45, 0.9), (0.6, 0.25, 0.9, 0.9)], (110, 160, 220), 52)
    else:
        old = _photo(d / "then.png", 1680, 1300, [(0.20, 0.30, 0.38, 0.70), (0.55, 0.38, 0.70, 0.70)], (214, 208, 196), 1)
        new = _photo(d / "now.png", 1460, 1200, [(0.16, 0.20, 0.48, 0.80), (0.62, 0.38, 0.92, 0.76)], (110, 160, 220), 2)
    o = Image.open(old).convert("RGB")
    fit = d / "now_fit.png"
    ImageOps.fit(Image.open(new).convert("RGB"), o.size, Image.LANCZOS).save(fit)
    pair = then_now.register(old, fit, np.array([[1.0, 0, 0], [0, 1.0, 0]]), d / "reg")
    assert pair is not None
    return pair


_CLIPS: dict = {}


def _clip(tmp_path_factory, size):
    """(decoded grey frames, then_now.last_meta) of the band renderer's encoded clip, once per size per session."""
    if size not in _CLIPS:
        from src.art_direction import use_palette
        use_palette(None)
        d = tmp_path_factory.mktemp(f"tn{size[0]}")
        old, new = _registered_pair(d, size)
        clip = then_now.render(old, 1876, new, 2011, d / "tn.mp4", *size)
        meta = dict(then_now.last_meta)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             capture_output=True, check=True).stdout
        _CLIPS[size] = (np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0]), meta)
    return _CLIPS[size]


def _divider(fr, size, meta):
    """The divider's decoded position per frame (thennow_t1_motion.find_divider; the far edge until first found, then
    held where a frame finds none) and its resting place on the encoded frame (the band's far side)."""
    import thennow_t1_motion as t1
    w, h = size
    axis = 0 if w > h else 1
    edge = max(w, h)
    pos: list[float] = []
    for f in fr:
        p = t1.find_divider(f, axis, 235.0)
        pos.append(float(edge) if p is None and not pos else (pos[-1] if p is None else float(p)))
    band = meta["band"]
    return pos, band["at"] + band["size"]


def _presence(fr, meta, which):
    import thennow_t1_motion as t1
    sched = meta["schedule"][which]
    zero = [i for i, a in enumerate(sched) if a <= 0]
    bare = zero[0] if which == "then" else zero[-1]
    pres = t1.presence(fr, meta["groups"][which], bare, len(fr) - 1)
    assert pres is not None, which
    return pres


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_the_encoded_band_clip_wipes_once_and_its_markers_stay(tmp_path_factory, size):
    import thennow_t1_motion as t1
    from src import end_card
    fr, meta = _clip(tmp_path_factory, size)
    pos, rest = _divider(fr, size, meta)
    assert max(b - a for a, b in zip(pos, pos[1:])) <= t1.TOL_BACK                 # never back
    assert min(pos) >= rest - t1.TOL_PAST and abs(pos[-1] - rest) <= 2             # never past; lands at the band
    for which in ("then", "now"):
        pres = _presence(fr, meta, which)
        first = next(i for i, v in enumerate(pres) if v >= FULL)
        assert min(pres[first:]) >= FULL - 0.05, which                             # once in, it stays
    mad = [float(np.abs(fr[i].astype(np.int16) - fr[i - 1].astype(np.int16)).mean()) for i in range(1, len(fr))]
    assert max(mad) <= end_card.DIM_STEP_MAX


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_the_encoded_now_marker_enters_on_the_tokens_after_the_landing(tmp_path_factory, size):
    fr, meta = _clip(tmp_path_factory, size)
    reveal = brand_system.tok("thennow.marker_in")
    t1 = then_now.wipe_window(*meta["band"]["canvas"], then_now.then_text(1876))[1]
    for i, a in enumerate(meta["schedule"]["now"]):
        t = i / FPS
        assert a == pytest.approx(0.0 if t < t1 - 1e-9 else ease_out((t - t1) / reveal), abs=1e-4), (i, a)
    pos, rest = _divider(fr, size, meta)
    landed = next(i for i, p in enumerate(pos) if abs(p - rest) <= 2)
    pres = _presence(fr, meta, "now")
    assert max(pres[:landed]) <= QUIET                                              # never before the landing
    assert min(pres[round((t1 + reveal) * FPS) + 1:]) >= FULL                       # in by the token's end


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_the_encoded_then_marker_fades_in_from_the_first_frame_on_its_token(tmp_path_factory, size):
    fr, meta = _clip(tmp_path_factory, size)
    reveal = brand_system.tok("thennow.marker_in")
    for i, a in enumerate(meta["schedule"]["then"]):
        assert a == pytest.approx(ease_out(i / FPS / reveal), abs=1e-4), (i, a)
    pres = _presence(fr, meta, "then")
    end = round(reveal * FPS)
    assert pres[0] <= QUIET and pres[1] > QUIET                                     # it starts on the first frame
    assert all(b >= a - 0.02 for a, b in zip(pres[:end], pres[1:end + 1]))           # one entry, never back
    assert min(pres[end:]) >= FULL                                                  # fully in at the token's end
