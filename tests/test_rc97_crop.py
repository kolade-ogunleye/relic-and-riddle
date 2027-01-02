"""rc97: the 9:16 window holds what counts in a photograph (src/photo_focus), never the middle of a wide subject. The
look is stubbed; everything after it is arithmetic. Each test fails with the change reverted."""
import json

import cv2
import numpy as np
import pytest
from PIL import Image

from src import config, free_llm, parallax, photo_focus as pf, picture_coverage as pc, subject_region as sr
from src.lineage import record_derived, sidecar

OUT = (1080, 1920)
MOVES = [m for m in parallax.PRESETS if m != parallax.MACRO]


def _photo(path, size=(3000, 2000), seed=1):
    rng = np.random.default_rng(seed)
    small = (rng.random((size[1] // 10, size[0] // 10, 3)) * 160 + 40).astype("uint8")
    Image.fromarray(small).resize(size).save(path, quality=90)
    return path


def _row(name, *box):
    return {"name": name, "box": list(box)}


def _focus(heads=(), parts=(), telling=None):
    return {"v": pf.VERSION, "heads": [_row(f"head {k}", *b) for k, b in enumerate(heads)],
            "parts": [_row(n, *b) for n, b in parts], "telling": _row("telling", *telling) if telling else None}


def _windows(view):
    return [tuple(a + (b - a) * k / 10 for a, b in zip(view["start"], view["end"], strict=True)) for k in range(11)]


def _on_frame(box, window, size, band=1920):
    """A box (fractions) where a window (px) shows it, in the output's px."""
    w, h = size
    k = 1080 / (window[2] - window[0])
    return ((box[0] * w - window[0]) * k, (box[1] * h - window[1]) * k, (box[2] * w - window[0]) * k,
            (box[3] * h - window[1]) * k)


@pytest.fixture(autouse=True)
def _clean():
    sr.clear_cache()
    yield
    sr.clear_cache()


@pytest.mark.parametrize("preset", MOVES)
@pytest.mark.parametrize("head", [(0.12, 0.24, 0.32, 0.52), (0.62, 0.2, 0.8, 0.45), (0.45, 0.3, 0.6, 0.6)])
def test_a_head_beside_the_middle_is_whole_and_in_the_free_area_all_along(tmp_path, preset, head):
    p = _photo(tmp_path / "wide.jpg")
    view = parallax.view_for(p, "", "", preset, focus=_focus([head]))
    if view is None:                                       # only where today's window already holds it
        assert head[0] == 0.45
        return
    assert not view["ground"] and view["cuts"] == 0
    free = pf.free_areas(OUT)[0]
    for w in _windows(view):
        assert 0 <= w[0] and w[2] <= 3000 and 0 <= w[1] and w[3] <= 2000
        x0, y0, x1, y1 = _on_frame(head, w, (3000, 2000))
        assert x0 >= free[0] - 1 and x1 <= free[2] + 1 and y0 >= free[1] - 1 and y1 <= free[3] + 1


def test_no_window_is_tighter_than_todays(tmp_path):
    p = _photo(tmp_path / "wide.jpg")
    rest = parallax.rest_window(cv2.imread(str(p)))
    for head in ((0.1, 0.2, 0.14, 0.27), (0.12, 0.24, 0.38, 0.52)):
        view = parallax.view_for(p, "", "", "push", focus=_focus([head]))
        assert view["start"][2] - view["start"][0] >= rest[2] - rest[0] - 1e-6


def test_the_line_comes_before_the_title_and_a_nose_stands_for_its_head():
    focus = _focus([(0.1, 0.1, 0.3, 0.4)], [("nose", (0.2, 0.2, 0.24, 0.26)), ("stone door", (0.7, 0.5, 0.8, 0.8)),
                                            ("inscription", (0.5, 0.8, 0.6, 0.85))], (0.0, 0.0, 0.5, 1.0))
    by_title = pf.holds(focus, "", "Who broke the nose?")
    assert by_title[0]["kind"] == "head" and by_title[0]["box"] == (0.1, 0.1, 0.3, 0.4)
    by_line = pf.holds(focus, "The doors stayed shut.", "Who broke the nose?")
    assert [h["kind"] for h in by_line[:2]] == ["named", "head"]     # with the head, or the head: never without it
    assert by_line[0]["box"] == (0.1, 0.1, 0.8, 0.8) and by_line[1]["box"] == (0.1, 0.1, 0.3, 0.4)
    assert pf.holds(focus, "Nobody knows.")[0]["kind"] == "head" and pf.holds(focus)[-1]["kind"] == "telling"
    assert pf.holds(None, "door") == [] and pf.holds(_focus()) == []


def test_two_heads_together_when_they_fit_else_one_and_the_other_not_cut(tmp_path):
    p = _photo(tmp_path / "pair.jpg")
    near = [(0.2, 0.3, 0.3, 0.5), (0.36, 0.3, 0.46, 0.5)]
    view = parallax.view_for(p, "", "", "push", focus=_focus(near))
    boxes = [[v * s for v, s in zip(h, (3000, 2000) * 2, strict=True)] for h in near]
    assert all(pf._share(b, w) > 0.999 for b in boxes for w in _windows(view))
    far = [(0.1, 0.3, 0.3, 0.6), (0.4, 0.3, 0.6, 0.6)]     # nearer than a window, wider together than one
    view = parallax.view_for(p, "", "", "push", focus=_focus(far))
    boxes = [[v * s for v, s in zip(h, (3000, 2000) * 2, strict=True)] for h in far]
    assert view["cuts"] == 0 and any(all(pf._share(b, w) > 0.999 for w in _windows(view)) for b in boxes)
    assert not any(pf.shown_cut(b, w) for b in boxes for w in _windows(view))


def test_a_head_wider_than_any_window_stands_on_the_ground(tmp_path):
    p = _photo(tmp_path / "close.jpg")
    head = (0.15, 0.05, 0.85, 0.95)
    view = parallax.view_for(p, "", "", "drift_left", focus=_focus([head]))
    assert view["ground"] and view["ground"] < 1920
    for w in _windows(view):
        x0, _y0, x1, _y1 = _on_frame(head, w, (3000, 2000))
        assert x0 >= -1 and x1 <= 1081
        assert (w[2] - w[0]) / (w[3] - w[1]) == pytest.approx(1080 / view["ground"], rel=1e-6)


def test_a_head_at_the_pictures_own_edge_fills_the_frame_and_shows_it_whole(tmp_path):
    p = _photo(tmp_path / "edge.jpg", (3000, 4000))
    head = (0.0, 0.14, 0.22, 0.315)
    view = parallax.view_for(p, "", "", "hook", focus=_focus([head]))
    assert not view["ground"]
    assert all(w[0] <= 1e-6 and pf._share([v * s for v, s in zip(head, (3000, 4000) * 2, strict=True)], w) > 0.999
               for w in _windows(view))


def test_todays_window_stands_where_nothing_counts_or_nothing_is_wrong(tmp_path):
    p = _photo(tmp_path / "wide.jpg")
    assert parallax.view_for(p, "", "", "push", focus=_focus()) is None
    assert parallax.view_for(p, "", "", "push", focus=None) is None
    assert parallax.view_for(p, "", "", "push", focus=_focus([(0.42, 0.25, 0.52, 0.45)])) is None
    assert parallax.view_for(p, "", "", "push", focus=_focus(telling=(0.0, 0.0, 0.9, 1.0))) is None   # too wide


def test_a_scans_paper_margin_stays_hidden(tmp_path):
    im = np.array(Image.open(_photo(tmp_path / "scan.jpg")))
    im[-90:] = 244                                          # a sheet's even margin along the foot
    Image.fromarray(im).save(tmp_path / "scan.png")
    area = pf.picture_area(Image.open(tmp_path / "scan.png"))
    assert 1880 < area[3] <= 1911 and area[1] == 0
    view = parallax.view_for(tmp_path / "scan.png", "", "", "push", focus=_focus([(0.1, 0.3, 0.38, 0.6)]))
    assert max(view["start"][3], view["end"][3]) <= 1911
    assert pf.picture_area(Image.open(tmp_path / "scan.jpg"))[3] == 2000


def test_the_same_answer_gives_the_same_window(tmp_path):
    p = _photo(tmp_path / "wide.jpg")
    focus = _focus([(0.1, 0.3, 0.3, 0.6), (0.4, 0.3, 0.6, 0.6)])
    assert parallax.view_for(p, "", "", "rise", focus=focus) == parallax.view_for(p, "", "", "rise", focus=focus)


# ---- the look
def _model(monkeypatch, fail=False, heads=((100, 100, 400, 300),)):
    calls = []

    def structured(system, content, schema, **kw):
        calls.append((schema.__name__, kw))
        if fail:
            raise free_llm.LLMError("503")
        assert schema is pf.Look, "a picture with a head needs no other look"
        return pf.Look(heads=[pf.Part(name="statue", box=list(b)) for b in heads],
                       parts=[pf.Part(name="nose", box=[200, 200, 250, 240]), pf.Part(name="bad", box=[5, 5, 5])],
                       telling=pf.Part(name="statue", box=[100, 100, 900, 600]))
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "ready", lambda: True)
    monkeypatch.setattr(free_llm, "structured", structured)
    return calls


def test_one_look_a_picture_kept_by_its_bytes_and_none_for_its_copies(tmp_path, monkeypatch):
    p = _photo(tmp_path / "a.jpg")
    calls = _model(monkeypatch)
    rec = pf.of(p)
    assert rec["heads"][0]["box"] == [0.1, 0.1, 0.3, 0.4] and [r["name"] for r in rec["parts"]] == ["nose"]
    assert calls[0][1]["task_class"] == "light"
    (tmp_path / "b.jpg").write_bytes(p.read_bytes())
    balanced = _photo(tmp_path / "balanced.jpg", seed=2)
    record_derived(balanced, [p], "colour_balance", {})
    cut = _photo(tmp_path / "cut.jpg", (3000, 1000), seed=3)
    record_derived(cut, [balanced], "text_crop", {"edge": "bottom", "pixels": [0, 0, 3000, 1000]})
    assert pf.of(tmp_path / "b.jpg") == rec == pf.of(balanced)
    assert pf.of(cut)["heads"][0]["box"] == pytest.approx([0.1, 0.2, 0.3, 0.8])
    assert len(calls) == 1


def test_a_copy_that_lost_the_head_has_none(tmp_path, monkeypatch):
    p = _photo(tmp_path / "a.jpg")
    _model(monkeypatch)
    chest = _photo(tmp_path / "chest.jpg", (900, 1600), seed=2)
    record_derived(chest, [p], "detail_crop", {"box": [0.1, 0.3, 0.4, 1.0]})
    assert pf.of(chest)["heads"] == []


def test_an_outage_is_not_kept_and_stops_the_looks(tmp_path, monkeypatch):
    calls = _model(monkeypatch, fail=True)
    assert [pf.of(_photo(tmp_path / f"{k}.jpg", (300, 200), seed=k)) for k in range(4)] == [None] * 4
    assert len(calls) == pf.FAILS_MAX and not pf.CACHE_FILE.exists()


def test_the_clip_is_drawn_through_the_window_and_its_record_says_so(tmp_path, monkeypatch):
    p = _photo(tmp_path / "wide.jpg")
    calls = _model(monkeypatch)
    out = parallax.render_scenes([p], [0.2], tmp_path / "px", 0.0, lines=["Nobody knows."], title="Who broke it?")
    assert [name for name, _ in calls] == ["Look"]          # no crop choice where the head decides
    view = json.loads(sidecar(out[0]).read_text(encoding="utf-8"))["settings"]["view"]
    assert view["kind"] == "head" and view["ground"] is None
    frame = cv2.VideoCapture(str(out[0])).read()[1]
    x0, y0, x1, y1 = (round(v) for v in view["start"])
    want = cv2.resize(cv2.imread(str(p))[y0:y1, x0:x1], (1080, 1920), interpolation=cv2.INTER_AREA)
    a, b = (cv2.resize(im, (54, 96), interpolation=cv2.INTER_AREA).astype(int) for im in (frame, want))
    assert np.abs(a - b).mean() < 3


def test_a_clip_on_the_ground_stands_on_its_own_picture_and_is_no_exception_in_a_reel(tmp_path, monkeypatch):
    from src.image_presentation import full_image_spans
    p = _photo(tmp_path / "close.jpg")
    _model(monkeypatch, heads=((50, 150, 950, 850),))
    out = parallax.render_scenes([p], [0.2], tmp_path / "px", 0.0, lines=["x"])
    view = json.loads(sidecar(out[0]).read_text(encoding="utf-8"))["settings"]["view"]
    assert view["kind"] == "head" and 0 < view["ground"] < 1920
    assert full_image_spans([out[0]], [0.0], [2.0]) == []
    assert full_image_spans([out[0]], [0.0], [2.0], upright=True) == []   # rc104
    frame = cv2.VideoCapture(str(out[0])).read()[1]
    assert frame[5].min() > 16 and frame[960].std() > 10     # no black above: the picture's own ground, dark and soft


def test_a_held_shot_keeps_the_composers_push_unless_a_head_needs_the_window(tmp_path, monkeypatch):
    p = _photo(tmp_path / "wide.jpg")
    _model(monkeypatch, heads=())
    assert parallax.render_scenes([p], [0.2], tmp_path / "a", 0.0, exempt_indices=[0], lines=["x"]) == [p]
    pf.CACHE_FILE.unlink()
    _model(monkeypatch)
    out = parallax.render_scenes([p], [0.2], tmp_path / "b", 0.0, exempt_indices=[0], lines=["x"])
    assert json.loads(sidecar(out[0]).read_text(encoding="utf-8"))["settings"]["preset"] == parallax.MACRO


# ---- detail crops
def test_a_detail_crop_shows_the_head_and_never_cuts_one(tmp_path, monkeypatch):
    im = np.full((2000, 3000, 3), 120, np.uint8)
    im[1200:] = np.random.default_rng(4).integers(0, 255, (800, 3000, 3), dtype=np.uint8)   # the busiest part: below
    p = tmp_path / "statue.png"
    Image.fromarray(im).save(p)
    head = [0.4, 0.1, 0.52, 0.4]
    monkeypatch.setattr(pf, "look", lambda path, ask=True: _focus([head]))
    crop, box = pc.detail_crop(p, tmp_path / "run", [], 9 / 16, min_width=300)
    assert pf._share(head, box) > 0.999
    assert pf.of(crop)["heads"]
    again = pc.detail_crop(p, tmp_path / "run", [box], 9 / 16, min_width=300)     # the head was shown: no part of it
    assert again is None or not pf.shown_cut(head, again[1])
    monkeypatch.setattr(pf, "look", lambda path, ask=True: None)
    assert pc.detail_crop(p, tmp_path / "run2", [], 9 / 16, min_width=300)[1][1] > 0.3     # as before without a look


def test_any_head_in_any_picture_is_held_whole_inside_the_picture():
    rng = np.random.default_rng(97)
    for _ in range(400):
        w, h = (int(v) for v in rng.integers(700, 5000, 2))
        heads = []
        for _k in range(int(rng.integers(1, 5))):
            x, y = rng.uniform(0, 0.95, 2)
            heads.append((float(x), float(y), float(min(1, x + rng.uniform(0.02, 0.9))),
                          float(min(1, y + rng.uniform(0.02, 0.9)))))
        cover = min(w, h * 9 / 16) / 1.18
        rest = ((w - cover) / 2, (h - cover * 16 / 9) / 2, (w + cover) / 2, (h + cover * 16 / 9) / 2)
        amount, sx, sy = parallax.PRESETS[MOVES[int(rng.integers(len(MOVES)))]]
        zoom = (1.0, 1.0 + amount) if amount > 0 else (1.0 - amount, 1.0)
        wanted = pf.holds(_focus(heads))
        view = pf.plan((w, h), OUT, rest, zoom, (sx * cover / 1080, sy * cover / 1080), wanted, heads)
        if view is None:                                   # today's window holds the first of them well
            continue
        boxes = [[v * s for v, s in zip(b, (w, h) * 2, strict=True)] for b in heads]
        for win in _windows(view):
            assert win[0] >= -1e-3 and win[1] >= -1e-3 and win[2] <= w + 1e-3 and win[3] <= h + 1e-3
            assert (win[2] - win[0]) / (win[3] - win[1]) == pytest.approx(1080 / (view["ground"] or 1920), rel=1e-3)
            assert any(pf._share(b, win) > 0.999 for b in boxes)


# ---- after review 1
def _own_views(tmp_path, monkeypatch, focus, size=(3000, 2000)):
    p = _photo(tmp_path / "topic.jpg", size)
    monkeypatch.setattr(pf, "look", lambda path, ask=True: focus)
    return p, parallax.shown_windows(p, "", "", tmp_path / "s.jpg")


@pytest.mark.parametrize("head", [(0.12, 0.24, 0.32, 0.52), (0.45, 0.2, 0.6, 0.5), (0.7, 0.3, 0.85, 0.6)])
def test_a_crop_does_not_look_like_its_own_photo_on_another_beat(tmp_path, monkeypatch, head):
    p, shown = _own_views(tmp_path, monkeypatch, _focus([head], telling=head))
    alone = pc.detail_crop(p, tmp_path / "a", [], 9 / 16, min_width=300)
    assert pc.overlap(alone[0], "", "", shown) > 0.5                 # the head again: what the review found
    beside = pc.detail_crop(p, tmp_path / "b", [], 9 / 16, min_width=300, taken=shown)
    assert pc.overlap(beside[0], "", "", shown) <= pc.DETAIL_MAX_IOU
    assert not pf.shown_cut(head, beside[1])


def test_a_crop_beside_its_photo_takes_a_named_part_before_mere_detail(tmp_path, monkeypatch):
    door = (0.8, 0.4, 0.86, 0.6)
    p, shown = _own_views(tmp_path, monkeypatch, _focus([(0.12, 0.24, 0.32, 0.52)], [("door", door)]))
    _crop, box = pc.detail_crop(p, tmp_path / "b", [], 9 / 16, min_width=300, taken=shown)
    assert pf._share(door, box) > 0.999


def test_a_narrow_photo_wholly_on_screen_gives_no_crop(tmp_path, monkeypatch):
    p, shown = _own_views(tmp_path, monkeypatch, _focus(), (1200, 2000))
    got = pc.detail_crop(p, tmp_path / "b", [], 9 / 16, min_width=300, taken=[(0.0, 0.0, 1.0, 1.0), *shown])
    assert got is None or pc.overlap(got[0], "", "", shown) <= pc.DETAIL_MAX_IOU


def test_the_plan_gate_counts_a_crop_like_its_photo_as_that_photo_again(tmp_path, monkeypatch):
    from src import scene_planner as sp
    p, shown = _own_views(tmp_path, monkeypatch, _focus([(0.12, 0.24, 0.32, 0.52)]))
    beats = [{"text": f"Line {k}."} for k in range(3)]
    alike = pc.detail_crop(p, tmp_path / "a", [], 9 / 16, min_width=300)[0]
    apart = pc.detail_crop(p, tmp_path / "b", [], 9 / 16, min_width=300, taken=shown)[0]
    other = _photo(tmp_path / "other.jpg", seed=9)
    rows = sp.crop_repeats(beats, [other, alike, p], "", tmp_path)
    assert [(r["beat"], r["first"]) for r in rows] == [(2, 3)]
    gate = sp.reel_photo_coverage([other, alike, p], [3.0] * 3, rows)
    assert not gate["ok"] and any("beat 2 looks like beat 3" in t for t in gate["problems"]) and not gate["repeats"]
    assert sp.crop_repeats(beats, [other, apart, p], "", tmp_path) == []
    assert sp.crop_repeats(beats, [other, alike, other], "", tmp_path) == []   # its photo is on no beat


def test_settle_cuts_another_part_of_the_same_photo(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src import scene_planner as sp
    p, _shown = _own_views(tmp_path, monkeypatch, _focus([(0.12, 0.24, 0.32, 0.52)]))
    monkeypatch.setattr(sp, "_approved_strong", lambda q: True)
    # The planner has just two photos here. A first import of image_review
    # during planning must never capture that small fixture's minimum.
    monkeypatch.setattr(sp, "config", SimpleNamespace(
        MIN_SCENE_IMAGES=2, VIDEO_WIDTH=config.VIDEO_WIDTH, VIDEO_HEIGHT=config.VIDEO_HEIGHT,
        REEL_PHOTO_HOLD_MAX=config.REEL_PHOTO_HOLD_MAX))
    alike = pc.detail_crop(p, tmp_path / "run", [], 9 / 16, min_width=300)[0]
    other = _photo(tmp_path / "other.jpg", seed=9)
    beats = [{"text": f"Line {k}."} for k in range(3)]
    fit = {"stopped": "off", "unshown": [], "tiers": [{"beat": 2, "tier": pc.DETAIL_CROP, "to": alike.name}]}
    scenes, after = sp.settle_repeats(beats, [other, alike, p], [3.0] * 3, fit, [other, p], None, "",
                                      work_dir=tmp_path / "run")
    assert scenes[0] == other and scenes[2] == p and scenes[1] != alike and pc.is_detail_crop(scenes[1])
    assert sp.crop_repeats(beats, scenes, "", tmp_path / "run") == [] and after["tiers"] == fit["tiers"]
    from src.image_review import required_photos
    assert required_photos() == config.MIN_SCENE_IMAGES == 9


def test_heads_away_from_the_telling_part_are_not_the_subject(tmp_path, monkeypatch):
    p = _photo(tmp_path / "a.jpg")
    passer = _focus([(0.95, 0.7, 0.96, 0.72)], telling=(0.3, 0.2, 0.6, 0.9))
    monkeypatch.setattr(pf, "look", lambda path, ask=True: passer)
    assert pf.of(p)["heads"] == [] and pf.holds(pf.of(p))[0]["kind"] == "telling"
    monkeypatch.setattr(pf, "look", lambda path, ask=True: _focus([(0.4, 0.1, 0.5, 0.3)], telling=(0.3, 0.2, 0.6, 0.9)))
    assert len(pf.of(p)["heads"]) == 1


def test_a_finding_of_the_video_check_has_the_picture_looked_at_again(tmp_path, monkeypatch):
    p = _photo(tmp_path / "a.jpg")
    calls = _model(monkeypatch)
    first = pf.of(p)
    copy = _photo(tmp_path / "copy.jpg", seed=2)
    record_derived(copy, [p], "colour_balance", {})
    assert pf.doubt(copy, "The crop shows sand, not the statue.") and not pf.doubt(p, "said twice")
    monkeypatch.setattr(free_llm, "ready", lambda: False)
    assert pf.of(p) == first and len(calls) == 1             # stands while nobody can look
    monkeypatch.setattr(free_llm, "ready", lambda: True)
    pf.of(p), pf.of(p)
    assert len(calls) == 2                                   # once a finding
    assert pf.doubt(p, "Still wrong.")
    pf.of(p)
    assert len(calls) == 3 and not pf.doubt(p, "And again.")  # RELOOKS_MAX
    assert not pf.doubt(_photo(tmp_path / "never.jpg", seed=5), "x")


def test_a_named_part_far_from_the_head_gives_way_and_evidence_is_no_sign(tmp_path):
    focus = _focus([(0.05, 0.2, 0.25, 0.5)], [("road sign", (0.9, 0.6, 0.95, 0.7))])
    p = _photo(tmp_path / "a.jpg")
    view = parallax.view_for(p, "A sign stands by the road.", "", "push", focus=focus)
    assert view["kind"] == "head"
    assert pf.holds(focus, "The stone shows signs of erosion.")[0]["kind"] == "head"
    assert pf.holds(focus, "It is a sign that water came.")[0]["kind"] == "head"
    assert pf.holds(focus, "The sign warns drivers.")[0]["kind"] == "named"


def test_a_turned_photo_is_turned_before_the_look(tmp_path, monkeypatch):
    import base64
    import io
    im = Image.new("RGB", (400, 200), "white")
    exif = im.getexif()
    exif[0x0112] = 6
    im.save(tmp_path / "turned.jpg", exif=exif)
    sent = []

    def structured(system, content, schema, **kw):
        sent.append(Image.open(io.BytesIO(base64.b64decode(content[1]["source"]["data"]))).size)
        raise free_llm.LLMError("503")
    _model(monkeypatch)
    monkeypatch.setattr(free_llm, "structured", structured)
    pf.of(tmp_path / "turned.jpg")
    assert sent == [(200, 400)] == [cv2.imread(str(tmp_path / "turned.jpg")).shape[1::-1]]
