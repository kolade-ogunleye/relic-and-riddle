"""Freeze cycle 6, THENNOW stream (panel 7; lander rulings 2026-11-27).

T1 (MO-T1 / MO-TN-REVERSE, MO2 8.0 on all 12 then-and-now cases): one eased wipe from the far edge straight to the
split, monotonic, on the motion tokens; both year markers stay shown once in; the old photo holds alone for its
marker's reading time, the split for both. Guarded on the production encode (then_now._encode) of a real render.
T2 (AD-T1 / CD-A1, Memnon 9:16): (a) each year plate in its own panel's calmest documented place; (b) a 9:16
unregistered pair laid out per panel at full width (its central half held, or contained), never a crop that halves
the subject to fill a panel.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import brand, brand_system, config, then_now


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docs/reviews/freeze-system-2026-11-15/corpus"))
FPS = config.VIDEO_FPS
TALL, WIDE = (1080, 1920), (1920, 1080)


def _photo(path: Path, w: int, h: int, blocks=(), sky=(214, 208, 196), seed=0) -> Path:
    """A photograph: a grained sky with dark textured blocks (x0, y0, x1, y1 as shares). No band at an edge (a flat
    or distinct edge band reads as a scan border or a caption strip and is cut before framing)."""
    rng = np.random.default_rng(seed)
    a = np.empty((h, w, 3), np.float32)
    a[:] = sky
    a += rng.normal(0, 7, (h, w, 1))                     # a photographed sky's grain
    for x0, y0, x1, y1 in blocks:
        X0, Y0, X1, Y1 = int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)
        a[Y0:Y1, X0:X1] = (70, 58, 48)
        a[Y0:Y1, X0:X1] += rng.normal(0, 30, (Y1 - Y0, X1 - X0, 1))
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(path)
    return path


def _tall_pair(tmp_path: Path) -> tuple[Path, Path]:
    """A pair of near-square pictures with two figures (0.92): registered, the 9:16 frame keeps their central half
    (0.59 of the width) and the THEN pane carries the figures (fit for 9:16; at 16:9 it shows 0.50 of the height)."""
    old = _photo(tmp_path / "then_t.png", 1200, 1300, [(0.12, 0.2, 0.42, 0.9), (0.58, 0.3, 0.86, 0.9)], seed=51)
    new = _photo(tmp_path / "now_t.png", 1150, 1250, [(0.1, 0.15, 0.45, 0.9), (0.6, 0.25, 0.9, 0.9)],
                 sky=(110, 160, 220), seed=52)
    return old, new


def _pair_for(tmp_path: Path, size) -> tuple[Path, Path]:
    """A registered pair fit for `size`: the near-square pair on 9:16, the landscape (Memnon-shaped) one on 16:9."""
    return _registered(tmp_path, *(_tall_pair(tmp_path) if size == TALL else _memnon_like(tmp_path)))


def _memnon_like(tmp_path: Path) -> tuple[Path, Path]:
    """Two photographs of one place framed apart, of different sizes (not registered), as the dev Memnon pair:
    a 1.29 landscape with two figures, and a 1.22 one whose larger figure stands left and the other far right."""
    old = _photo(tmp_path / "then.png", 1680, 1300, [(0.20, 0.30, 0.38, 0.70), (0.55, 0.38, 0.70, 0.70)], seed=1)
    new = _photo(tmp_path / "now.png", 1460, 1200, [(0.16, 0.20, 0.48, 0.80), (0.62, 0.38, 0.92, 0.76)],
                 sky=(110, 160, 220), seed=2)
    return old, new


# ------------------------------------------------------------------------------------------------ T1: the one wipe
@pytest.mark.parametrize("size", [TALL, WIDE])
def test_the_divider_travels_once_straight_to_the_split(size):
    """Lander ruling 2026-11-27 (T1): from the far edge to the settled split, never back, never past it. The old
    schedule (WIPE to_far 1.0 / hold_far 0.25 / settle 0.85, SWEEP_TO 0.8) went to 0.2 of the edge and back."""
    w, h = size
    edge, split = max(w, h), then_now._split_at(w, h)
    t0, t1 = then_now.wipe_window(w, h, "THEN 1876")
    pos = [then_now.divider_at(i / FPS, w, h, "THEN 1876") for i in range(int(then_now.CLIP_SECONDS * FPS))]
    assert all(b <= a + 1e-9 for a, b in zip(pos, pos[1:]))                     # monotonic
    assert min(pos) == pytest.approx(split) and pos[0] == edge                   # never past the split
    assert all(p == edge for i, p in enumerate(pos) if i / FPS <= t0)            # the old photo whole until read
    assert all(p == pytest.approx(split) for i, p in enumerate(pos) if i / FPS >= t1)
    steps = [a - b for a, b in zip(pos, pos[1:])]
    assert max(steps) <= brand_system.tok("motion.wipe_step") + 1e-6          # the token's peak speed
    assert not any(hasattr(then_now, k) for k in ("WIPE", "SWEEP_TO", "SETTLE_MAX_STEP", "settle_seconds"))


def test_the_wipe_reads_the_motion_tokens():
    """BC: no local constant restates a motion value; a brand that moves the tokens moves the wipe."""
    base = then_now.wipe_seconds(*TALL), then_now.then_dwell("THEN 1876")
    with brand.use(brand.DEFAULT_BRAND.derive("probe wipe", system={"motion.wipe_step": 40.0, "thennow.marker_in": 0.45})):
        moved = then_now.wipe_seconds(*TALL), then_now.then_dwell("THEN 1876")
    assert moved[0] < base[0] and moved[1] == pytest.approx(base[1] + 0.05, abs=1 / FPS)
    assert then_now.wipe_progress(0.0, *TALL) == 0 and then_now.wipe_progress(then_now.CLIP_SECONDS, *TALL) == 1


@pytest.mark.parametrize("size", [TALL, WIDE])
@pytest.mark.parametrize("years", [(1876, 2011), (1934, 2018), (1890, 1990)])
def test_each_view_is_long_enough_to_read(size, years):
    """The dwell rule: the old photo alone for its marker's entry (thennow.marker_in) and its text read twice at
    motion.caption_cps (never under the composer's reading need); the split, after the NOW marker's entry, for both
    markers' text read twice."""
    then_text = then_now.then_text(years[0])
    both = f"{then_text} {then_now.kicker_word('now', years[1])} {years[1]}"
    reveal = brand_system.tok("thennow.marker_in")
    assert then_now.read_seconds(then_text) >= 2 * len(then_text) / brand_system.tok("motion.caption_cps") - 1e-9
    assert then_now.read_seconds(then_text) >= len(then_text) * config.CAPTION_READ_PER_CHAR + config.CAPTION_READ_BASE
    assert then_now.then_dwell(then_text) >= reveal + then_now.read_seconds(then_text) - 1e-9
    assert then_now.hold_seconds(*size, then_text) >= then_now.read_seconds(both)


def _encoded(tmp_path, old, new, size, years=(1876, 2011)):
    from src.art_direction import use_palette
    use_palette(None)
    clip = then_now.render(old, years[0], new, years[1], tmp_path / f"tn_{size[0]}.mp4", size[0], size[1])
    meta = dict(then_now.last_meta)
    w, h = size
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w), meta


# ---------------------------------------------------------------------- T2: what production draws (review round 1)
def _registered(tmp_path: Path, old: Path, new: Path, name: str = "reg") -> tuple[Path, Path]:
    """A registered pair as production's source() returns it: through then_now.register (here the identity matrix,
    the recent photo cover-fitted to the old one's frame: no real registered pair exists in dev)."""
    from PIL import ImageOps
    o = Image.open(old).convert("RGB")
    fit = tmp_path / f"{name}_fit.png"
    ImageOps.fit(Image.open(new).convert("RGB"), o.size, Image.LANCZOS).save(fit)
    pair = then_now.register(old, fit, np.array([[1.0, 0, 0], [0, 1.0, 0]]), tmp_path / name)
    assert pair is not None
    return pair


def test_an_unregistered_pair_is_refused_by_production_and_recorded(tmp_path, monkeypatch):
    """Review round 1 (lander ruling 2026-11-27): an unregistered pair is not a then-and-now. make() draws nothing
    when source() finds no registered pair and writes why beside the run; render() of an unregistered pair (a
    board stand-in) is drawn as at base, recorded "unregistered" (the 9:16 'panels' layout is withdrawn)."""
    monkeypatch.setattr(then_now, "source", lambda topic, wd: then_now.LAST_REFUSAL.append(
        {"old": 1, "reason": "not registered: the pair does not share a viewpoint"}) or None)
    clip, credits = then_now.make({"location": {"name": "x"}}, tmp_path)
    assert clip is None and credits == []
    rec = json.loads((tmp_path / then_now.REFUSAL_SIDECAR).read_text(encoding="utf-8"))
    assert rec["drawn"] is False and "not registered" in rec["refused"][0]["reason"]
    old, new = _memnon_like(tmp_path)
    for size in (TALL, WIDE):
        a, b, info = then_now.frame_pair(old, new, *size)
        assert info["registered"] is False and "not registered" in info["unregistered"]
        assert "panels" not in info and info.get("layout") is None
        assert not hasattr(then_now, "panel_geometry")


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_a_registered_window_keeps_the_pictures_central_half(tmp_path, size):
    """Round 3 (R4, ruling 2026-11-27): a registered pair is one picture on one shared window, drawn only on a window
    that keeps the picture's central half on both axes (never redefined for a wide picture)."""
    old, new = _pair_for(tmp_path, size)
    _, _, info = then_now.frame_pair(old, new, *size)
    assert info["registered"] is True and not info.get("unfit"), info
    big = (round(size[0] * (1 + then_now.PUSH)), round(size[1] * (1 + then_now.PUSH)))
    with Image.open(old) as im:
        psize = im.size
    win = then_now._cover_window(psize, big, info.get("zoom", 1.0), info.get("v_centre", 0.5), info.get("u_centre", 0.5))
    assert then_now.keeps_centre(win, psize, big) and then_now.central_region() == (0.25, 0.25, 0.75, 0.75)


def test_a_wide_picture_is_unfit_for_916_and_refused(tmp_path, monkeypatch):
    """R4: a 4:3 registered picture shows 0.42 of its width at 9:16: it cannot keep its central half, so the pair is
    unfit for 9:16, recorded, refused by render() and written beside the run by make(); 16:9 is decided on its own.
    (Round 2 redefined the centre for it and drew it, cutting both Memnon colossi.)"""
    old, new = _registered(tmp_path, *_memnon_like(tmp_path))
    _, _, tall = then_now.frame_pair(old, new, *TALL)
    _, _, wide = then_now.frame_pair(old, new, *WIDE)
    assert "central half" in tall["unfit"] and not wide.get("unfit")
    with pytest.raises(then_now.Unfit):
        then_now.render(old, 1876, new, 2011, tmp_path / "x.mp4", *TALL)
    monkeypatch.setattr(then_now, "source", lambda topic, wd: (old, {"year": 1876}, new, {"year": 2011}))
    assert then_now.make({"location": {"name": "x"}}, tmp_path, *TALL) == (None, [])
    rec = json.loads((tmp_path / then_now.REFUSAL_SIDECAR).read_text(encoding="utf-8"))
    assert rec["drawn"] is False and rec["refused"][-1]["format"] == "1080x1920"
    assert "central half" in rec["refused"][-1]["reason"]


def test_a_then_pane_that_stays_empty_is_never_drawn(tmp_path):
    """R4: no fallback window. A near-square registered picture (it keeps its central half at 9:16) whose THEN pane
    is empty sky and whose subject no window can lift into the pane without leaving the central half: unfit for
    9:16, recorded, refused (round 2 drew it centred with its record still saying 'THEN pane empty')."""
    rng = np.random.default_rng(21)
    a = np.full((1300, 1200, 3), 222, np.float32) + rng.normal(0, 2, (1300, 1200, 1))   # an empty sky
    a[900:] = rng.integers(30, 200, (400, 1200, 1))                                     # a busy foot
    old = tmp_path / "old.png"
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(old)
    reg = _registered(tmp_path, old, old)
    _, _, info = then_now.frame_pair(reg[0], reg[1], *TALL)
    assert info.get("gate") == "THEN pane empty" and info.get("unfit"), info
    assert info["window"] in ("none (unfit)", "centred (no window found)")
    with pytest.raises(then_now.Unfit):
        then_now.render(reg[0], 1876, reg[1], 2011, tmp_path / "x.mp4", *TALL)


def test_make_records_its_early_refusals_truly(tmp_path, monkeypatch):
    """An early return (no location name) is recorded as itself, not as an unregistered pair."""
    then_now.LAST_REFUSAL.clear()
    assert then_now.make({"location": {}}, tmp_path) == (None, [])
    rec = json.loads((tmp_path / then_now.REFUSAL_SIDECAR).read_text(encoding="utf-8"))
    assert rec["refused"][-1]["reason"] == "no location name to search"


def test_a_registered_916_pair_keeps_the_shared_window(tmp_path):
    old = _photo(tmp_path / "o.png", 1600, 1200, [(0.3, 0.3, 0.6, 0.8)], seed=7)
    new = _photo(tmp_path / "n.png", 1600, 1200, [(0.3, 0.3, 0.6, 0.8)], sky=(110, 160, 220), seed=8)
    _, _, info = then_now.frame_pair(old, new, *TALL)
    assert info["registered"] is True and "panels" not in info


def _plan_only(monkeypatch, tmp_path, old, new, size, years=(1876, 2011)):
    monkeypatch.setattr(then_now, "_encode", lambda frames, out, n, **k: out)
    then_now.render(old, years[0], new, years[1], tmp_path / "x.mp4", size[0], size[1])
    return dict(then_now.last_meta)


# The real dev pairs (Memnon, Roman, every then_k x now_k_j, both formats) are measured by the corpus scripts
# docs/reviews/freeze-system-2026-11-15/corpus/thennow_t1_motion.py and thennow_t2_layout.py (CI has no dev runs).


# ------------------------------------------------------------------------ review round 1: B2, B3, D5, D6
PALETTES = ("default", "second", "second-colours")


def _palette(name: str):
    sys.path.insert(0, str(ROOT / "docs/reviews/freeze-system-2026-11-15"))
    import board
    board.configure_palette(ROOT, name)


@pytest.fixture
def default_brand_after():
    yield
    brand.configure(None)


def test_the_split_reads_both_markers_at_both_ends_of_the_wipe_range():
    """D6: the split's hold after the NOW marker's entry covers both markers' reading time (the longest pair,
    'THEN 0000 LATER 0000') at both ends of motion.wipe_step's range; a brand breaking it is refused at configure."""
    lo, hi = brand_system.TOKEN_RANGES["motion.wipe_step"]
    assert then_now.timing_problems(brand.DEFAULT_BRAND.system) == []
    for step in (lo, hi):
        cfg = brand.DEFAULT_BRAND.derive(f"wipe {step}", system={"motion.wipe_step": step})
        assert then_now.timing_problems(cfg.system) == []
        for size in (TALL, WIDE):
            t = then_now.timing(brand_system.tok("thennow.marker_in"), step, brand_system.tok("motion.caption_cps"), *size)
            assert t["hold"] >= t["need"]
    # round 3 (R5): the joint is thennow.marker_in with motion.wipe_step only, declared with their ranges; refused at
    # configuration with both named. motion.reveal (the end card's) keeps its whole declared range again.
    assert brand_system.TOKEN_TIMING_JOINT == ("thennow.marker_in", "motion.wipe_step")
    mlo, mhi = brand_system.TOKEN_RANGES["thennow.marker_in"]
    brand.DEFAULT_BRAND.derive("fast wipe, slow marker", system={"thennow.marker_in": mhi, "motion.wipe_step": hi})
    with pytest.raises(ValueError, match="thennow.marker_in and motion.wipe_step interact"):
        brand.DEFAULT_BRAND.derive("slow wipe, slow marker", system={"thennow.marker_in": mhi, "motion.wipe_step": lo})
    for reveal in brand_system.TOKEN_RANGES["motion.reveal"]:
        brand.DEFAULT_BRAND.derive(f"reveal {reveal}", system={"motion.reveal": reveal})   # never the clip's concern


def test_the_markers_enter_on_their_own_token():
    """R5: the clip's markers enter on thennow.marker_in, not motion.reveal (a token mutation still changes the clip)."""
    base = then_now.then_dwell("THEN 1876"), then_now.divider_at(1.45, *TALL)
    with brand.use(brand.DEFAULT_BRAND.derive("reveal", system={"motion.reveal": 0.7})):
        assert (then_now.then_dwell("THEN 1876"), then_now.divider_at(1.45, *TALL)) == base
    with brand.use(brand.DEFAULT_BRAND.derive("marker", system={"thennow.marker_in": 0.3})):
        assert then_now.then_dwell("THEN 1876") < base[0] and then_now.divider_at(1.45, *TALL) < base[1]


# ------------------------------------------------------------------------------------ review round 4: G1, N1
def test_a_searched_subject_with_no_passing_window_is_unfit_not_drawn(tmp_path):
    """G1(a): a near-square registered picture keeps its central half at 9:16 and has a subject the T7 search finds
    (a busy foot under an empty sky), but no window lifts it into the THEN pane while keeping the central half: the
    path Wieliczka 9:16 takes. Its window is "none (unfit)" and nothing is drawn (base's fallback drew it)."""
    rng = np.random.default_rng(23)       # large enough for the search's zoom (FRAME_MIN_SOURCE)
    a = np.full((2600, 2400, 3), 222, np.float32) + rng.normal(0, 2, (2600, 2400, 1))
    a[2000:] = rng.integers(20, 230, (600, 2400, 1))                    # a busy foot: the search's subject top
    old = tmp_path / "old.png"
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(old)
    reg = _registered(tmp_path, old, old)
    _, _, info = then_now.frame_pair(reg[0], reg[1], *TALL)
    assert info["registered"] is True and info["gate"] == "THEN pane empty"
    assert info["subject_top_share"] is not None                         # the search had a subject to place
    assert info["window"] == "none (unfit)" and "none of the searched windows" in info["unfit"]
    with pytest.raises(then_now.Unfit):
        then_now.render(reg[0], 1876, reg[1], 2011, tmp_path / "x.mp4", *TALL)


def test_the_central_half_keep_is_one_token_for_both_formats(tmp_path, default_brand_after):
    """N1: a window passes when it keeps at least thennow.central_keep (0.95) of the central half on each axis, the
    same on 9:16 and 16:9. A 0.86 portrait at 16:9 keeps 0.93 of the half's height: refused at 0.95, drawn at 0.9
    (token mutation); a 1.29 landscape at 9:16 keeps 0.84 of the half's width: refused at either."""
    port = _registered(tmp_path, *(_photo(tmp_path / f"p{k}.png", 1000, 1160, [(0.2, 0.2, 0.8, 0.9)], seed=60 + k)
                                   for k in (0, 1)), name="port")
    land = _registered(tmp_path, *_memnon_like(tmp_path), name="land")
    assert then_now.frame_pair(*port, *WIDE)[2].get("unfit")
    assert then_now.frame_pair(*land, *TALL)[2].get("unfit")
    brand.configure(brand.DEFAULT_BRAND.derive("keep 0.9", system={"thennow.central_keep": 0.9}))
    assert not then_now.frame_pair(*port, *WIDE)[2].get("unfit")
    assert then_now.frame_pair(*land, *TALL)[2].get("unfit")
