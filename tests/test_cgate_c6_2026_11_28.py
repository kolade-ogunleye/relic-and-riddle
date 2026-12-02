"""Freeze c6 cgate (2026-11-28; operator decision 1, C:/tmp/qf-handoff/decisions/OPERATOR-DECISIONS-2026-11-28.md:
option C-gate of the caption study C:/tmp/qf-scratch-c6/capstudy/README.md). Each caption burst is shown from its
first frame in its final, centred layout; words not yet spoken are DIM (COL_FUTURE, derived per palette:
brand.caption_dim); each word brightens to bone or gold over CAPTION_WORD_EASE_MS as it is spoken; nothing moves,
nothing spoken dims again, the plate never changes size. The dim words stay at or above 4.5:1 on the plate after the
delivery encode (the release gate judges every drawn word).

Review fixes (lander rulings 2026-11-28, C:/tmp/qf-handoff/queue/REVIEW-cgate-c6.md): no keyline (it drew a visible
outline); the caption gate's letter surround starts 2 px off any coverage, its 1 px band judged at its median; the dim
re-derived at the lowest target that holds a margin (5.0); the gate reads each master on the clock it was burned on;
an accent that changes less than a plain word as it is spoken is refused."""
import json
import re
import shutil
import subprocess

import numpy as np
import pytest

from src import brand, config, video_composer as vc, video_qa
from src.brand_system import GATES

NARRATION = ("Beneath the old city lies a maze carved by hand. It reaches roughly 280 feet deep, about eighteen "
             "levels of tunnels and halls. Up to 20,000 people could shelter here, with livestock and food.")


def _words():
    words, t = [], 0.0
    for w in NARRATION.split():
        words.append({"word": w, "start": round(t, 3), "dur": 0.32})
        t += 0.36
    return words


def _second():
    """The second test palette (every colour's red and blue swapped), its STONE_LT kept warm stone (review fix 5,
    lander ruling 2026-11-28: with the swapped blue stone its blue accent changed by dE00 18.5 as it was spoken, under
    a plain word's 20.1, and the palette is refused for that)."""
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    pal["STONE_LT"] = base.palette["STONE_LT"]
    return base.derive("Second test brand", palette=pal)


def _second_swapped():
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    return base.derive("Second test brand, swapped stone", palette=pal)


def _third():
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (min(255, v[1] + 12), v[0], max(0, v[2] - 12)))
           for k, v in base.palette.items()}
    return base.derive("Third test brand", palette=pal)


PALETTES = {"default": lambda: brand.DEFAULT_BRAND, "second": _second, "third": _third}


# ---------------------------------------------------------------- the token and its derivation
def test_the_dim_is_the_future_colour_derived_from_the_palette():
    """COL_FUTURE is the one dim token (no parallel colour): STONE_LT moved toward the worst-case plate to the furthest
    1 % step still at CAPTION_DIM_TARGET (5.0:1, the lowest target that holds a 0.15 margin over the gate after the
    encode: handback "Review fixes"). Default: (160, 154, 143) at step 0.17, 5.00:1 on (42, 44, 48)."""
    r = brand.caption_dim_record()
    assert r["rgb"] == (160, 154, 143) and r["step"] == 0.17 and r["plate"] == (42, 44, 48)
    assert r["target"] == brand.caption_dim_target() == brand.CAPTION_DIM_TARGET == 5.0
    assert GATES["contrast.place"] < r["target"] < GATES["contrast.kicker"]
    assert vc._col_future() == brand.ass_colour(r["rgb"]) == vc.COL_FUTURE
    assert r["dim_on_plate"] >= r["target"]
    stone, plate = brand.STONE_LT, r["plate"]
    s = r["step"] + brand.CAPTION_DIM_STEP   # one step further is under the target: the dimmest that holds
    nxt = tuple(round(b * (1 - s) + p * s) for b, p in zip(stone, plate))
    assert brand._ratio(nxt, plate) < r["target"]


@pytest.mark.parametrize("name", sorted(PALETTES))
def test_every_palette_derives_a_dim_at_the_target_that_reads_apart_from_bone(name):
    cfg = PALETTES[name]()
    r = brand.caption_dim_record(cfg)
    assert r["ok"] and r["dim_on_plate"] >= r["target"] and not brand.caption_dim_problems(cfg)
    assert r["bone_over_dim"] >= brand.CAPTION_DIM_STEP_MIN
    assert r["de_gold_dim"] - r["de_bone_dim"] >= brand.CAPTION_DIM_ACCENT_MARGIN == 1.0   # round 9: a real margin
    with brand.use(cfg, validate=False):
        assert vc._col_future() == brand.ass_colour(r["rgb"])


def test_a_palette_whose_dim_cannot_meet_the_bar_is_refused():
    dark = brand.DEFAULT_BRAND.derive("Dark stone", palette={"STONE_LT": (70, 70, 70)})
    assert brand.caption_dim_problems(dark) and "CAPTION_DIM_TARGET" in brand.caption_dim_problems(dark)[0]
    with pytest.raises(brand.BrandRefused, match="caption dim"):
        brand.configure(dark)
    assert brand._active is brand.DEFAULT_BRAND


def test_a_palette_whose_bone_cannot_stand_above_the_dim_is_refused():
    dull = brand.DEFAULT_BRAND.derive("Dull bone", palette={"BONE": (150, 146, 140)})
    probs = brand.caption_dim_problems(dull)
    assert probs and "BONE" in probs[0]


def test_an_accent_that_changes_less_than_a_plain_word_is_separated_by_construction():
    """Review fix 5 (lander ruling): dE00 GOLD-dim must be at least dE00 BONE-dim. Captype c8 round 8 (lander ruling on
    round 6: by construction, not a refusal): the swapped-stone second palette (a blue accent near the cool dim's
    lightness: dE00 18.5 under a plain word's 20.1 on the lightness step alone) derives its dim toward its own
    luminance's grey by the least step that separates them, its contrast kept; the default and the warm-stone fix need
    no step and are untouched. Round 9 (lander ruling on round 8: 0.016 dE00 was a pass by rounding): separated means
    by CAPTION_DIM_ACCENT_MARGIN (1.0 dE00), so the least step is 0.73: (154, 157, 158), 21.50 against 20.33."""
    cfg = _second_swapped()
    r = brand.caption_dim_record(cfg)
    assert r["neutral_step"] == 0.73 and r["rgb"] == (154, 157, 158)
    assert r["de_gold_dim"] - r["de_bone_dim"] >= 1.0 and r["dim_on_plate"] >= r["target"]
    assert r["bone_over_dim"] >= brand.CAPTION_DIM_STEP_MIN and not brand.caption_dim_problems(cfg)
    # the least step: one step less leaves the accent nearer the dim than bone
    base = tuple(round(b * 0.86 + p * 0.14) for b, p in zip(cfg.colour("STONE_LT"), r["plate"]))
    grey = brand._grey_of(base)
    prev = tuple(round(v * 0.28 + g * 0.72) for v, g in zip(base, grey))
    assert brand.delta_e2000(cfg.colour("GOLD"), prev) < brand.delta_e2000(cfg.colour("BONE"), prev) + 1.0
    for kept in (brand.DEFAULT_BRAND, _second()):
        assert brand.caption_dim_record(kept)["neutral_step"] == 0.0 and not brand.caption_dim_problems(kept)


def test_the_evidence_palettes_hold_the_accent_margin_by_construction():
    """Captype c8 round 9 (lander ruling on round 8): in every evidence palette (render_surfaces: default, second,
    second-colours, third) the accent changes as it is spoken by at least CAPTION_DIM_ACCENT_MARGIN (1.0 dE00) more
    than a plain word. Fails if any palette's margin falls under 1.0, or if the construction stops reaching it."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docs/reviews/quality-fixes-2026-11/QF-35a"))
    import render_surfaces as rs
    cfgs = {"default": brand.DEFAULT_BRAND, "second": rs.second_brand(brand, "Montserrat"),
            "second-colours": rs.second_brand(brand, None), "third": rs.third_brand(brand)}
    margins = {}
    for name, cfg in cfgs.items():
        r = brand.caption_dim_record(cfg)
        margins[name] = round(r["de_gold_dim"] - r["de_bone_dim"], 2)
        assert r["dim_on_plate"] >= r["target"] and not brand.caption_dim_problems(cfg), name
    assert min(margins.values()) >= brand.CAPTION_DIM_ACCENT_MARGIN, margins
    assert margins == {"default": 4.82, "second": 1.1, "second-colours": 1.1, "third": 7.57}
    # the default's dim (its caption pixels) is untouched by the margin
    assert brand.caption_dim_record(brand.DEFAULT_BRAND)["rgb"] == (160, 154, 143)


def test_a_margin_under_one_de00_is_refused():
    """The margin is a gate, not a tie: a dim whose accent change beats a plain word's by under 1.0 dE00 is a
    problem (the round-8 dim of the second palettes, 0.016, is one)."""
    cfg = _second_swapped()
    r = dict(brand.caption_dim_record(cfg))
    r["rgb"] = (151, 157, 160)   # round 8's dim: 20.28 against 20.27
    r["de_gold_dim"] = brand.delta_e2000(cfg.colour("GOLD"), r["rgb"])
    r["de_bone_dim"] = brand.delta_e2000(cfg.colour("BONE"), r["rgb"])
    assert 0 <= r["de_gold_dim"] - r["de_bone_dim"] < 1.0
    import unittest.mock as um
    with um.patch.object(brand, "caption_dim_record", return_value=r):
        probs = brand.caption_dim_problems(cfg)
    assert probs and "accent" in probs[0] and "1.0 more" in probs[0]


def test_an_accent_no_grey_dim_separates_is_refused():
    """The construction's limit: a palette whose accent no dim up to the neutral grey separates from a plain word (a
    near-grey accent at the dim's lightness) is refused when configured, as before."""
    grey_accent = brand.DEFAULT_BRAND.derive("Grey accent", palette={"GOLD": (176, 170, 160)})
    r = brand.caption_dim_record(grey_accent)
    assert r["de_gold_dim"] < r["de_bone_dim"]
    probs = brand.caption_dim_problems(grey_accent)
    assert probs and "accent" in probs[0] and "dE00" in probs[0]
    with pytest.raises(brand.BrandRefused, match="caption dim"):
        brand.configure(grey_accent)
    assert brand._active is brand.DEFAULT_BRAND
    assert round(brand.delta_e2000((243, 237, 226), (160, 154, 143)), 1) == 21.1


# ---------------------------------------------------------------- the drawn file
TOK = re.compile(r"\{([^}]*)\}|([^{]+)")


def _events(path, style="CapText"):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Dialogue:") and f",{style}," in line:
            p = line.split(",", 9)
            out.append((p[1], p[2], p[9]))
    return out


def _states(body):
    """[(word, colour, easing, alpha)] per drawn piece: colour is the last \\c of its block (an ease's target),
    easing whether that block eases its colour."""
    out, colour, easing, alpha = [], None, False, "00"
    for tag, text in TOK.findall(body):
        if tag:
            for a in re.findall(r"\\alpha&H([0-9A-Fa-f]{2})&", tag.split("\\t(")[0]):
                alpha = a.upper()
            if re.search(r"\\t\([^)]*\\alpha&H00&", tag):
                alpha = "00"
            cs = re.findall(r"\\c(&H[0-9A-Fa-f]{8}&)", tag)
            if cs:
                colour, easing = cs[-1].upper(), "\\t(" in tag and "\\c" in tag.split("\\t(", 1)[1]
            continue
        for w in text.split():
            out.append((w, colour, easing, alpha))
    return out


@pytest.mark.parametrize("kw", [{}, {"first_frame_whole": 0.5}, {"width": 1920, "height": 1080}],
                         ids=["9x16_reveal", "9x16_first_frame_whole", "16x9"])
def test_each_burst_is_whole_from_its_first_frame_dim_until_spoken_and_never_dims_again(tmp_path, kw):
    path = vc.VideoComposer().build_subtitles(_words(), tmp_path / "c.ass", emphasis=["280 feet"], **kw)
    fut = vc._col_future().upper()
    reading = {c.upper() for c in (vc._col_past(), vc._col_emphasis())}
    plates = _events(path, "CapBox")
    texts = _events(path)
    dim_seen = 0
    for ps, pe, _ in plates:
        mine = [e for e in texts if ps <= e[0] < pe]
        per_y = {}
        for s, e, body in mine:
            y = re.search(r"\\pos\(([-\d.]+),([-\d.]+)\)", body).group(2)
            per_y.setdefault(y, []).append(_states(body))
        for y, evs in per_y.items():
            words = [[w for w, *_ in ev] for ev in evs]
            assert all(w == words[-1] for w in words), (ps, words)
            spoken_before: set[int] = set()
            for ev in evs:
                for k, (w, colour, easing, alpha) in enumerate(ev):
                    assert alpha == "00" or (ev is evs[0]), (w, ps)   # only the burst's first event fades in
                    assert colour in reading | {fut}, (w, colour)
                    if colour == fut and not easing:
                        dim_seen += 1
                        assert k not in spoken_before, f"{w} dimmed again at {ps}"
                    else:
                        spoken_before.add(k)
    assert dim_seen > 20 or kw.get("first_frame_whole") is not None and dim_seen > 10
    assert "\\bord" not in path.read_text(encoding="utf-8").split("[Events]")[1]   # review fix 1: no keyline


def test_the_spoken_word_eases_from_the_dim_on_the_word_ease_with_its_head_start(tmp_path):
    path = vc.VideoComposer().build_subtitles(_words(), tmp_path / "c.ass")
    fut, bone = vc._col_future(), vc._col_past()
    ease = config.CAPTION_WORD_EASE_MS
    head = vc.CAPTION_FIRST_WORD_HEAD_MS
    bodies = [b for _, _, b in _events(path)]
    later = f"{{\\c{fut}\\fscx100\\fscy100\\t(0,{ease},\\c{bone})}}"
    first = f"{{\\c{vc.colour_ease_start(fut, bone, head / ease)}\\fscx100\\fscy100\\t(0,{ease - head},\\c{bone})}}"
    dim = f"{{\\c{fut}\\fscx100\\fscy100}}"
    assert sum(later in b for b in bodies) > 10 and sum(first in b for b in bodies) >= 3
    assert sum(dim in b for b in bodies) > 20
    assert not any("\\bord" in b or "\\3c" in b for b in bodies)   # review fix 1: no outline on any word
    lead = f"{{\\alpha&HFF&\\t(0,{config.CAPTION_PLATE_FADE_IN_MS},\\alpha&H00&)}}"
    assert not any("\\alpha" in b.replace(lead, "") for b in bodies)   # no alpha but the plate's own fade-in
    assert not hasattr(config, "CAPTION_DIM_KEYLINE_EM")


def test_a_burst_at_a_pause_fades_in_with_its_plate_and_hands_over_in_one_frame(tmp_path):
    path = vc.VideoComposer().build_subtitles(_words(), tmp_path / "c.ass")
    plates = _events(path, "CapBox")
    texts = _events(path)
    lead = f"{{\\alpha&HFF&\\t(0,{config.CAPTION_PLATE_FADE_IN_MS},\\alpha&H00&)}}"
    for ps, pe, pbody in plates:
        first = [b for s, _, b in texts if s == ps]
        fades_in = f"\\fad({config.CAPTION_PLATE_FADE_IN_MS}," in pbody
        assert first and all((lead in b) == fades_in for b in first), (ps, pbody[:80])
        assert not any(lead in b for s, _, b in texts if ps < s < pe)


def test_the_contrast_record_judges_the_dim_and_refuses_a_dim_under_the_bar(tmp_path, monkeypatch):
    comp = vc.VideoComposer()
    path = comp.build_subtitles(_words(), tmp_path / "c.ass")
    rec = json.loads(path.with_name(path.stem + vc.CAPTION_CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    dims = [e for e in rec["elements"] if e["name"].endswith(" dim")]
    assert dims and rec["dim"] >= brand.caption_dim_target() - 0.01 and all(e["drawn"] == rec["dim"] for e in dims)
    monkeypatch.setattr(vc, "_col_future", lambda: brand.ass_colour((80, 80, 80)))
    with pytest.raises(vc.RenderError, match="dim"):
        comp.build_subtitles(_words(), tmp_path / "d.ass")


# ---------------------------------------------------------------- after the delivery encode, on the worst plate
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg with libass is needed")
STRESS = ("Why does ancient Roman concrete endure while modern buildings crumble? Workmen wove wax into mortar "
          "by AD 128, and many walls still stand")


def _all_dim(text, dim):
    """Every caption word drawn in the dim, still (no ease): the gate then reads only the dim."""
    out = []
    for ln in text.splitlines():
        if ln.startswith("Dialogue:") and ",CapText," in ln:
            head, body = ln.split(",", 9)[:9], ln.split(",", 9)[9]
            body = re.sub(r"\\t\(0,\d+,\\c&H[0-9A-Fa-f]{8}&\)", "", body)
            body = re.sub(r"\\c&H[0-9A-Fa-f]{8}&", lambda m: "\\c" + dim, body)
            ln = ",".join(head) + "," + body
        out.append(ln)
    return "\n".join(out) + "\n"


def _burn(ass, master, ground="white", size="1080x1920", dur=8, retime=True):
    from src.encoding import RGB_TO_BT709, delivery_video_encoder
    chain = (f"scale=in_color_matrix=bt709:in_range=tv,format=gbrp16le,{'settb=AVTB,' if retime else ''}"
             f"subtitles='{video_qa._ffmpeg_path(ass)}':fontsdir='{video_qa._ffmpeg_path(config.FONTS_DIR)}',"
             f"{RGB_TO_BT709}")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={ground}:s={size}:r=30:d={dur}",
                    "-vf", chain, *delivery_video_encoder(), "-pix_fmt", "yuv420p", "-r", "30", str(master)],
                   check=True, timeout=600)


@needs_ffmpeg
@pytest.mark.parametrize("name", sorted(PALETTES))
def test_the_dim_passes_the_release_gate_after_the_delivery_encode_on_the_worst_plate(tmp_path, name):
    """The worst plate the system draws (the palette's INK at the caption alpha over a white ground), the real caption
    file (build_subtitles: the embedded caption face, the clip's size, the plates) with every word drawn in the
    palette's dim, burned in 16-bit RGB on the master's clock and encoded by the delivery encoder; the release gate
    reads every frame."""
    cfg = PALETTES[name]()
    with brand.use(cfg, validate=False):
        ass = vc.VideoComposer().build_subtitles(
            [{"word": w, "start": round(0.05 + 0.3 * i, 3), "dur": 0.28} for i, w in enumerate(STRESS.split())],
            tmp_path / "c.ass")
        dim = brand.ass_colour(brand.caption_dim(cfg))
    ass.write_bytes(_all_dim(ass.read_text(encoding="utf-8"), dim).encode("utf-8"))
    master = tmp_path / "m.mp4"
    _burn(ass, master)
    v = video_qa.caption_contrast(master, ass, tmp_path / "out", clock=video_qa.CAPTION_CLOCK_AVTB)
    assert v["bursts"] >= 3
    assert not video_qa.caption_findings(v), video_qa.caption_findings(v)[:3]


# ---------------------------------------------------------------- the gate's letter surround (lander ruling 2026-11-28)
def test_the_surround_starts_two_px_off_any_coverage_and_the_first_px_band_is_judged_at_its_median():
    from src import typography
    assert video_qa.CAPTION_SURROUND_FROM == 2 and video_qa.CAPTION_EDGE_BAND_PCT == 50
    mask = np.zeros((60, 90), np.uint8)
    mask[20:40, 10:20] = 255      # two letters 6 px apart
    mask[20:40, 26:36] = 255
    old = typography.glyph_parts(mask)
    new = typography.glyph_parts(mask, surround_from=2, with_band=True)
    assert len(old) == len(new) == 2
    for (_, _, ring_old, _, _), (_, _, ring_new, _, _, band) in zip(old, new):
        ys, xs = np.divmod(ring_new, mask.shape[1])
        assert set(ring_new) < set(ring_old) and len(band)
        near = np.zeros_like(mask, bool)
        near[19:41, 9:21] = True
        near[19:41, 25:37] = True
        assert not near[ys, xs].any()                       # nothing within 1 px of either letter's coverage
        by, bx = np.divmod(band, mask.shape[1])
        assert near[by, bx].all()


def _light_halo_case(halo):
    """Bone letters on the dark plate, with (or without) a 1 px light halo of the same lightness hugging them: the
    halo is drawn content, so the letter no longer reads against the plate at its edge."""
    h, w = 80, 140
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:] = (42, 44, 48)
    cov = np.zeros((h, w), np.uint8)
    for x in (20, 60, 100):
        cov[20:60, x:x + 14] = 255
    rgb[cov > 0] = (243, 237, 226)
    if halo:
        import cv2
        ring = (cv2.dilate((cov > 0).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & (cov == 0)
        rgb[ring] = (190, 186, 178)
    return rgb, cov


def test_a_halo_confined_to_the_first_px_band_still_blocks():
    """Review item 2b (lander ruling): text whose only failure is in the 1 px band (a light halo hugging it) still
    reads under the bar: the band is judged at its median, which a halo lifts and the encode's few lit pixels do not."""
    rgb, cov = _light_halo_case(True)
    with_guard = video_qa.caption_frame_reading(rgb, cov, video_qa.CAPTION_SURROUND_FROM,
                                                video_qa.CAPTION_EDGE_BAND_PCT)[0]
    no_guard = video_qa.caption_frame_reading(rgb, cov, video_qa.CAPTION_SURROUND_FROM, None)[0]
    old = video_qa.caption_frame_reading(rgb, cov)[0]
    assert old < 4.5 and with_guard < 4.5 and no_guard > 4.5      # the guard is what catches it
    clean = video_qa.caption_frame_reading(*_light_halo_case(False), video_qa.CAPTION_SURROUND_FROM,
                                           video_qa.CAPTION_EDGE_BAND_PCT)[0]
    assert clean > 10


def test_a_few_lit_pixels_in_the_first_px_band_do_not_block():
    """The encode's ringing: a few pixels of the 1 px band lit by the letter (1 in 6), the rest plate: the old 1-4 px
    surround read them, the ruled one does not, and the median guard stays clear."""
    rgb, cov = _light_halo_case(False)
    dim = (160, 154, 143)
    rgb[cov > 0] = dim
    import cv2
    band = np.argwhere((cv2.dilate((cov > 0).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & (cov == 0))
    for y, x in band[::6]:
        rgb[y, x] = (150, 145, 136)
    new = video_qa.caption_frame_reading(rgb, cov, video_qa.CAPTION_SURROUND_FROM, video_qa.CAPTION_EDGE_BAND_PCT)[0]
    old = video_qa.caption_frame_reading(rgb, cov)[0]
    assert old < 4.5 < new


# ---------------------------------------------------------------- the clock each master was burned on (review item 4)
def test_the_gate_classes_each_frame_on_the_clock_the_master_was_burned_on():
    assert video_qa._frame_ms(279, 30.0) == 9299 and video_qa._frame_ms(280, 30.0) == 9333
    assert video_qa._frame_ms(279, 30.0, video_qa.CAPTION_CLOCK_FRAME_RATE) == 9300
    assert video_qa._frame_ms(0, 30.0) == 0 and video_qa._frame_ms(30, 30.0) == 1000
    with pytest.raises(ValueError):
        video_qa._frame_ms(1, 30.0, "wall")


def test_the_burn_clock_is_read_from_the_masters_own_record(tmp_path):
    m = tmp_path / "x_master.mp4"
    comp = tmp_path / "x_master.composition.json"
    with pytest.raises(video_qa.CaptionClockUnknown, match="no readable composition record"):
        video_qa.caption_burn_clock(m)
    comp.write_text(json.dumps({"caption_clock": "frame_rate"}), encoding="utf-8")
    assert video_qa.caption_burn_clock(m) == "frame_rate"
    table = video_qa.caption_renderer_clocks()
    pre = next(h for h, c in table.items() if c == "frame_rate")
    post = next(h for h, c in table.items() if c == "avtb")
    comp.write_text(json.dumps({"renderer_sha256": pre}), encoding="utf-8")
    assert video_qa.caption_burn_clock(m) == "frame_rate"
    comp.write_text(json.dumps({"renderer_sha256": post}), encoding="utf-8")
    assert video_qa.caption_burn_clock(m) == "avtb"
    comp.write_text(json.dumps({"renderer_sha256": "0" * 64, "full_image_spans": []}), encoding="utf-8")
    assert video_qa.caption_burn_clock(m) == "avtb"
    comp.write_text(json.dumps({"renderer_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(video_qa.CaptionClockUnknown, match="cannot be determined"):
        video_qa.caption_burn_clock(m)
    # the table holds this tree's history: the version that brought settb=AVTB in (QF-04) is the first "avtb"
    assert len(table) > 100 and set(table.values()) == {"frame_rate", "avtb"}


def test_compose_video_records_the_clock_it_burns_on():
    src = (vc.Path(vc.__file__)).read_text(encoding="utf-8")
    assert '"caption_clock": "avtb"' in src and "fps={VIDEO_FPS},settb=AVTB" in src


@needs_ffmpeg
@pytest.mark.parametrize("clock", ["avtb", "frame_rate"])
def test_a_hand_over_on_a_frame_is_read_on_the_burst_the_master_shows_on_either_clock(tmp_path, clock):
    """Two back-to-back bursts handing over exactly on frame 12 (0.40 s): burned on the AVTB clock the master still
    shows the old burst there (drawn at 399 ms), on the frame-rate clock the new one; the gate, told the clock the
    master was burned on (its record), reads the burst it shows on both, never the other burst's letters (1.00:1)."""
    words = [{"word": w, "start": s, "dur": 0.25} for w, s in
             (("Stone", 0.07), ("arches.", 0.2), ("Timber", 0.467), ("roofs.", 0.75))]
    ass = vc.VideoComposer().build_subtitles(words, tmp_path / "c.ass")
    assert ",0:00:00.40," in ass.read_text(encoding="utf-8")
    master = tmp_path / "m.mp4"
    _burn(ass, master, ground="0x808080", dur=1.5, retime=clock == "avtb")
    (tmp_path / "m.composition.json").write_text(json.dumps({"caption_clock": clock}), encoding="utf-8")
    v = video_qa.caption_contrast(master, ass, tmp_path / "out")
    assert v["clock"] == clock
    assert not video_qa.caption_findings(v), video_qa.caption_findings(v)[:3]
    wrong = "frame_rate" if clock == "avtb" else "avtb"
    w = video_qa.caption_contrast(master, ass, tmp_path / "out2", clock=wrong)
    assert any("1.0" in f for f in video_qa.caption_findings(w))   # the other clock misreads the hand-over


# ---------------------------------------------------------------- the review tools read a word from its reveal (item 6)
def test_the_corpus_tools_count_a_word_read_from_its_reveal_not_from_its_burst(tmp_path):
    import sys
    from pathlib import Path
    corpus = Path(__file__).resolve().parents[1] / "docs/reviews/freeze-system-2026-11-15/corpus"
    sys.path.insert(0, str(corpus))
    try:
        import captions_c6
    finally:
        sys.path.remove(str(corpus))
    captions_c6.FUTURE = vc._col_future().upper()
    words = [{"word": w, "start": 0.3 * i, "dur": 0.25} for i, w in enumerate("Stone arches carry roofs".split())]
    path = vc.VideoComposer().build_subtitles(words, tmp_path / "c.ass")
    per_line: dict = {}
    for start, _, body in _events(path):
        y = re.search(r"\\pos\(([-\d.]+),([-\d.]+)\)", body).group(2)
        per_line.setdefault(y, []).append([w for w, _, vis in captions_c6.parse_text(body) if vis])
    first = list(per_line.values())[0]
    assert first[0] == ["Stone"]                         # on the burst's first frame only the first word is read
    for seq in per_line.values():                        # each line's read words only grow, one reveal at a time
        assert all(len(a) <= len(b) for a, b in zip(seq, seq[1:])), seq
    assert sorted(w for seq in per_line.values() for w in seq[-1]) == sorted(["Stone", "arches", "carry", "roofs"])


# ---------------------------------------------------------------- re-review at 9d7f3196 (lander rulings 2026-11-28)
@needs_ffmpeg
def test_a_light_halo_round_bone_caption_blocks_through_the_release_gate(tmp_path, monkeypatch):
    """Re-review ruling 1: the edge-band guard, end to end. Bone caption words with a 1 px light halo (libass bord 1,
    a light outline colour) on the brand plate, burned on the master's clock and encoded by the delivery encoder: the release
    gate blocks. With the guard disconnected the same master passes (the 2-4 px surround alone does not see a 1 px
    halo): the guard is what blocks it."""
    words = [{"word": w, "start": round(0.05 + 0.3 * i, 3), "dur": 0.28}
             for i, w in enumerate("Stone arches carry the weight of the dome".split())]
    ass = vc.VideoComposer().build_subtitles(words, tmp_path / "c.ass")
    bone, halo = vc._col_past(), "&H00C8C8C8&"
    lines = []
    for ln in ass.read_text(encoding="utf-8").splitlines():
        if ln.startswith("Dialogue:") and ",CapText," in ln:
            head, body = ln.split(",", 9)[:9], ln.split(",", 9)[9]
            body = re.sub(r"\\t\(0,\d+,\\c&H[0-9A-Fa-f]{8}&\)", "", body)
            body = re.sub(r"\\c&H[0-9A-Fa-f]{8}&", lambda m: "\\c" + bone + "\\bord1\\3c" + halo, body)
            ln = ",".join(head) + "," + body
        lines.append(ln)
    ass.write_text("\n".join(lines) + "\n", encoding="utf-8")
    master = tmp_path / "m.mp4"
    _burn(ass, master, ground="0x404040", dur=3)
    v = video_qa.caption_contrast(master, ass, tmp_path / "out", clock=video_qa.CAPTION_CLOCK_AVTB)
    assert video_qa.caption_findings(v), "a 1 px light halo round bone letters must block"
    monkeypatch.setattr(video_qa, "CAPTION_EDGE_BAND_PCT", None)
    off = video_qa.caption_contrast(master, ass, tmp_path / "off", clock=video_qa.CAPTION_CLOCK_AVTB)
    assert not video_qa.caption_findings(off) and off["min"] > 4.5   # the guard, not the ring, catches it


def test_a_letter_with_no_measurable_ground_fails_closed():
    """Re-review ruling 2: a letter enclosed by its neighbours' coverage (a 1 px gap all round) has no surround 2 px
    off any coverage and no first-px band of its own: its frame has no reading and says why (it was skipped)."""
    h, w = 90, 90
    cov = np.zeros((h, w), np.uint8)
    cov[10:80, 10:80] = 255          # an enclosing letter with a 22 px hole
    cov[34:56, 34:56] = 0
    cov[35:55, 35:55] = 255          # a letter in the hole, 1 px of uncovered gap all round
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:] = (42, 44, 48)
    rgb[cov > 0] = (243, 237, 226)
    val, why = video_qa.caption_frame_reading(rgb, cov, video_qa.CAPTION_SURROUND_FROM, video_qa.CAPTION_EDGE_BAND_PCT)
    assert val is None and "no measurable ground" in why, (val, why)
    # the same letter with room round it is measured
    cov2 = np.zeros((h, w), np.uint8)
    cov2[35:55, 35:55] = 255
    rgb2 = np.zeros((h, w, 3), np.uint8)
    rgb2[:] = (42, 44, 48)
    rgb2[cov2 > 0] = (243, 237, 226)
    assert video_qa.caption_frame_reading(rgb2, cov2, video_qa.CAPTION_SURROUND_FROM,
                                          video_qa.CAPTION_EDGE_BAND_PCT)[0] > 10
