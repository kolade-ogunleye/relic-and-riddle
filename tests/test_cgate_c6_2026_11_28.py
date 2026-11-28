"""Freeze c6 cgate (2026-11-28; operator decision 1, C:/tmp/qf-handoff/decisions/OPERATOR-DECISIONS-2026-11-28.md:
option C-gate of the caption study C:/tmp/qf-scratch-c6/capstudy/README.md). Each caption burst is shown from its
first frame in its final, centred layout; words not yet spoken are DIM (COL_FUTURE, derived per palette:
brand.caption_dim); each word brightens to bone or gold over CAPTION_WORD_EASE_MS as it is spoken; nothing moves,
nothing spoken dims again, the plate never changes size. The dim words stay at or above 4.5:1 on the plate after the
delivery encode (the release gate judges every drawn word)."""
import re
import shutil
import subprocess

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
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    return base.derive("Second test brand", palette=pal)


def _third():
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (min(255, v[1] + 12), v[0], max(0, v[2] - 12)))
           for k, v in base.palette.items()}
    return base.derive("Third test brand", palette=pal)


PALETTES = {"default": lambda: brand.DEFAULT_BRAND, "second": _second, "third": _third}


# ---------------------------------------------------------------- the token and its derivation
def test_the_dim_is_the_future_colour_derived_from_the_palette():
    """COL_FUTURE is the one dim token (no parallel colour): STONE_LT moved toward the worst-case plate to the furthest
    1 % step still at the target, contrast.kicker (5.5:1; calibrated on the release gate: handback). Default:
    (168, 162, 150) at step 0.11, 5.51:1 on (42, 44, 48)."""
    r = brand.caption_dim_record()
    assert r["rgb"] == (168, 162, 150) and r["step"] == 0.11 and r["plate"] == (42, 44, 48)
    assert r["target"] == brand.caption_dim_target() == GATES["contrast.kicker"] >= GATES["contrast.place"]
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
    """[(word, colour, easing)] per drawn piece: colour is the last \\c of its block (an ease's target), easing
    whether that block eases its colour; also whether any piece is transparent."""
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
        # every event of a burst draws the burst's full word list (one line each)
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


def test_the_spoken_word_eases_from_the_dim_on_the_word_ease_with_its_head_start(tmp_path):
    path = vc.VideoComposer().build_subtitles(_words(), tmp_path / "c.ass")
    fut, bone = vc._col_future(), vc._col_past()
    ease = config.CAPTION_WORD_EASE_MS
    head = vc.CAPTION_FIRST_WORD_HEAD_MS
    bodies = [b for _, _, b in _events(path)]
    size = re.search(r"\\fs(\d+)", bodies[0])
    fs = int(size.group(1)) if size else config.FONT_SIZE_ASS
    k = config.CAPTION_DIM_KEYLINE_EM * fs
    ink = brand.ass_colour(brand.INK)
    # a later word: from the dim and its full keyline; the burst's first word: its head start into both eases
    later = f"{{\\c{fut}\\fscx100\\fscy100\\bord{round(k, 2):g}\\3c{ink}\\t(0,{ease},\\c{bone}\\bord0)}}"
    first = (f"{{\\c{vc.colour_ease_start(fut, bone, head / ease)}\\fscx100\\fscy100"
             f"\\bord{round(k * (1 - head / ease), 2):g}\\3c{ink}\\t(0,{ease - head},\\c{bone}\\bord0)}}")
    dim = f"{{\\c{fut}\\fscx100\\fscy100\\bord{round(k, 2):g}\\3c{ink}}}"
    assert sum(later in b for b in bodies) > 10 and sum(first in b for b in bodies) >= 3
    assert sum(dim in b for b in bodies) > 20
    # a spoken word carries no keyline: every keyline is the dim's, or one easing away
    for b in bodies:
        for tag in re.findall(r"\{([^}]*)\}", b):
            if "\\bord" in tag:
                assert f"\\c{fut}" in tag or "\\bord0)" in tag, tag
    lead = f"{{\\alpha&HFF&\\t(0,{config.CAPTION_PLATE_FADE_IN_MS},\\alpha&H00&)}}"
    assert not any("\\alpha" in b.replace(lead, "") for b in bodies)   # no alpha but the plate's own fade-in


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
    import json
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


def _all_dim(text, dim, ink):
    """Every caption word drawn in the dim with its keyline (config.CAPTION_DIM_KEYLINE_EM of the line's size), still
    (no ease): the gate then reads only the dim."""
    out = []
    for ln in text.splitlines():
        if ln.startswith("Dialogue:") and ",CapText," in ln:
            head, body = ln.split(",", 9)[:9], ln.split(",", 9)[9]
            fs = re.search(r"\\fs(\d+)", body)
            key = f"{round(config.CAPTION_DIM_KEYLINE_EM * (int(fs.group(1)) if fs else config.FONT_SIZE_ASS), 2):g}"
            body = re.sub(r"\\t\(0,\d+,\\c&H[0-9A-Fa-f]{8}&(\\bord0)?\)", "", body)
            body = re.sub(r"\\bord[\d.]+\\3c&H[0-9A-Fa-f]{8}&", "", body)
            body = re.sub(r"\\c&H[0-9A-Fa-f]{8}&", lambda m: "\\c" + dim, body)
            body = body.replace("\\fscy100}", "\\fscy100\\bord" + key + "\\3c" + ink + "}")
            ln = ",".join(head) + "," + body
        out.append(ln)
    return "\n".join(out) + "\n"


@needs_ffmpeg
@pytest.mark.parametrize("name", sorted(PALETTES))
def test_the_dim_passes_the_release_gate_after_the_delivery_encode_on_the_worst_plate(tmp_path, name):
    """The worst plate the system draws (the palette's INK at the caption alpha over a white ground), the real caption
    file (build_subtitles: the embedded caption face, the clip's size, the plates) with every word drawn in the
    palette's dim and its keyline, burned in 16-bit RGB on the master's clock and encoded by the delivery encoder; the
    release gate reads every frame. Letters with narrow gaps (W, M, A, Y; tight pairs) are where the encode lights the
    dim's surround (handback HANDBACK-cgate-c6.md: without the keyline 3.21:1 at a 4.87 design)."""
    from src.encoding import RGB_TO_BT709, delivery_video_encoder
    cfg = PALETTES[name]()
    with brand.use(cfg, validate=False):
        ass = vc.VideoComposer().build_subtitles(
            [{"word": w, "start": round(0.05 + 0.3 * i, 3), "dur": 0.28} for i, w in enumerate(STRESS.split())],
            tmp_path / "c.ass")
        ink = brand.ass_colour(cfg.colour("INK"))
        dim = brand.ass_colour(brand.caption_dim(cfg))
    text = _all_dim(ass.read_text(encoding="utf-8"), dim, ink)
    ass.write_bytes(text.encode("utf-8"))
    master = tmp_path / "m.mp4"
    chain = (f"scale=in_color_matrix=bt709:in_range=tv,format=gbrp16le,settb=AVTB,subtitles='{video_qa._ffmpeg_path(ass)}'"
             f":fontsdir='{video_qa._ffmpeg_path(config.FONTS_DIR)}',{RGB_TO_BT709}")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=1080x1920:r=30:d=8", "-vf",
                    chain, *delivery_video_encoder(), "-pix_fmt", "yuv420p", "-r", "30", str(master)], check=True,
                   timeout=600)
    v = video_qa.caption_contrast(master, ass, tmp_path / "out")
    assert v["bursts"] >= 3
    assert not video_qa.caption_findings(v), video_qa.caption_findings(v)[:3]



# ---------------------------------------------------------------- the gate reads the master's clock
def test_the_gate_classes_each_frame_on_the_masters_clock():
    """compose_video burns the captions after fps, settb=AVTB: frame 279 at 30 fps is drawn at 9299 ms, not 9300, so
    a hand-over written at 9.30 s still shows the old burst on that frame (the shipped Roman master, frames 279 and
    1341). The gate's frame plan and its mask use that clock."""
    assert video_qa._frame_ms(279, 30.0) == 9299 and video_qa._frame_ms(280, 30.0) == 9333
    assert video_qa._frame_ms(0, 30.0) == 0 and video_qa._frame_ms(30, 30.0) == 1000


@needs_ffmpeg
def test_a_hand_over_on_a_frame_is_read_on_the_burst_the_master_shows(tmp_path):
    """Two back-to-back bursts handing over exactly on frame 12 (0.40 s), burned as compose_video burns (settb=AVTB):
    with the mask on the frame-rate clock the gate read the new burst's letters on the old burst's pixels (1.00:1)."""
    from src.encoding import RGB_TO_BT709, delivery_video_encoder
    words = [{"word": w, "start": s, "dur": 0.25} for w, s in
             (("Stone", 0.07), ("arches.", 0.2), ("Timber", 0.467), ("roofs.", 0.75))]
    ass = vc.VideoComposer().build_subtitles(words, tmp_path / "c.ass")
    text = ass.read_text(encoding="utf-8")
    assert ",0:00:00.40," in text   # the hand-over is written on frame 12 (drawn at 399 ms on the master)
    master = tmp_path / "m.mp4"
    chain = (f"scale=in_color_matrix=bt709:in_range=tv,format=gbrp16le,settb=AVTB,subtitles='{video_qa._ffmpeg_path(ass)}'"
             f":fontsdir='{video_qa._ffmpeg_path(config.FONTS_DIR)}',{RGB_TO_BT709}")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x808080:s=1080x1920:r=30:d=1.5", "-vf",
                    chain, *delivery_video_encoder(), "-pix_fmt", "yuv420p", "-r", "30", str(master)], check=True,
                   timeout=600)
    v = video_qa.caption_contrast(master, ass, tmp_path / "out")
    assert not video_qa.caption_findings(v), video_qa.caption_findings(v)[:3]
