"""Q-01 (rc-subjectcrop): the Reel's photo crop is the window that shows the line. A road photo (3872 x 2592) matched
its line by a sign at its right edge (about x 2846-3415) and the centred 9:16 crop cut the sign. A wide photo's
candidate windows (left, centre, right) are now shown side by side to one light look with the line, which picks one
(src/parallax.chosen_box, src/beat_images.crop_choice); a trusted subject region wins with no look; no answer keeps
the centred crop byte for byte. Each test fails with the change reverted."""
import cv2
import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, free_llm, improve, parallax, photo_subject, subject_region as sr

W, H = 968, 648                  # the road photo's geometry at a quarter (3872 x 2592)
SIGN = (711, 854)                # its sign's columns at that scale (2846-3415 / 4)
OUT = (1274, 2265)               # the Reel's base crop: 1080 x 1920 with parallax.OVERSCAN
LINE = "Yet this arid plateau still prompts visitors to ask."


def _road(path=None):
    """Noise (no featureless sky), the 'sign' a flat red block at the right edge."""
    rng = np.random.default_rng(1)
    rgb = (rng.random((H, W, 3)) * 160 + 40).astype("uint8")
    rgb[200:450, SIGN[0]:SIGN[1]] = (255, 0, 0)
    if path is not None:
        Image.fromarray(rgb).save(path, quality=95)
    return rgb


def _red_columns(rgb):
    red = (rgb[..., 0] > 230) & (rgb[..., 1] < 30) & (rgb[..., 2] < 30)
    return int(red.any(axis=0).sum())


def _base_crop(rgb, out_w, out_h):
    """The crop as it was before Q-01 (7e4acf18), for the byte-identity check."""
    h, w = rgb.shape[:2]
    target = out_w / out_h
    if w / h > target:
        cw = int(h * target)
        x0 = (w - cw) // 2
        gray = cv2.cvtColor(rgb[:, x0:x0 + cw], cv2.COLOR_RGB2GRAY)
        if float(gray[:int(h * 0.35), :].std()) < 14.0 and float(gray[int(h * 0.60):, :].std()) > 22.0:
            crop_h, crop_w = int(h / 1.25), int(cw / 1.25)
            x0_sub = max(0, min(w - crop_w, (w - crop_w) // 2))
            return cv2.resize(rgb[h - crop_h:, x0_sub:x0_sub + crop_w], (out_w, out_h),
                              interpolation=cv2.INTER_LANCZOS4)
        return cv2.resize(rgb[:, x0:x0 + cw], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
    cw, ch = w, int(w / target)
    y0 = (h - ch) // 2
    return cv2.resize(rgb[y0:y0 + ch, :cw], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    sr.clear_cache()
    monkeypatch.setattr(beat_images, "CROP_CHOICE_FILE", tmp_path / "crop_choice.json", raising=False)
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True, raising=False)
    yield
    sr.clear_cache()


def _model(monkeypatch, answer="C", fail=False):
    """The light vision model: answers `answer` (or raises); returns the list of calls."""
    calls = []

    def structured(system, content, schema, **kw):
        if schema is not beat_images.CropChoice:          # rc97's look at what counts in the picture: no answer here
            raise free_llm.LLMError("not stubbed")
        calls.append((content[0]["text"], kw))
        if fail:
            raise free_llm.LLMError("503")
        return schema(window=answer, reason="A reserve sign stands beside the road.")
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "ready", lambda: True)
    monkeypatch.setattr(free_llm, "structured", structured)
    return calls


def _reviewed(monkeypatch, path, box):
    """`box` as the photograph's REVIEWED box (data/cover_art_direction.json's record, bound to its bytes)."""
    from src import cover_design
    digest = photo_subject._sha256(path)
    real = cover_design.reviewed_focus

    def reviewed(p, kept=None):
        if photo_subject._sha256(p) == digest:
            return {"focus_box": list(box), "sha256": digest, "reviewed": "test"}
        return real(p, kept)
    monkeypatch.setattr(cover_design, "reviewed_focus", reviewed)
    sr.clear_cache()


@pytest.mark.parametrize("w,h,n", [(3872, 2592, 3),     # the road photo (Nazca beat 10)
                                   (9930, 4623, 5),     # Richat scene_01, the hook shot
                                   (3840, 2160, 5),     # 16:9
                                   (5568, 3712, 3)])    # 3:2
def test_the_candidate_windows_always_hold_the_centred_crop(w, h, n):
    target = OUT[0] / OUT[1]
    starts, cw = parallax.windows(w, h, target)
    assert cw == int(h * target) and len(starts) == n
    assert starts[0] == 0 and starts[-1] == w - cw                    # the whole width
    assert starts[n // 2] == (w - cw) // 2                            # the middle one is the old centred crop


def test_a_photo_no_wider_than_the_frame_has_no_choice():
    target = OUT[0] / OUT[1]
    assert parallax.windows(1128, 2007, target)[0] == []              # 9:16 already
    assert parallax.windows(int(2592 * target) + 100, 2592, target)[0] == []   # windows a sliver apart


def _render(monkeypatch):
    seen = []

    def render(image, out, duration, preset, variant=0, box=None):
        seen.append(box)
        out.write_bytes(b"clip")
        from src.lineage import record_derived
        record_derived(out, [image], "parallax", {})
        return out
    monkeypatch.setattr(parallax, "available", lambda: True)
    monkeypatch.setattr(parallax, "render_clip", render)
    return seen


def test_the_chosen_window_is_the_one_render_clip_draws(tmp_path, monkeypatch, caplog):
    p = tmp_path / "road.jpg"
    _road(p)
    calls = _model(monkeypatch, "C")
    seen = _render(monkeypatch)
    caplog.set_level("INFO", logger="src.parallax")
    parallax.render_scenes([p, p], [2.0, 2.0], tmp_path / "parallax", 0.4, lines=["Opening line.", LINE])
    cw = int(H * OUT[0] / OUT[1])
    assert seen == [[(W - cw) / W, 0.0, 1.0, 1.0]] * 2 and len(calls) == 2
    assert LINE in calls[1][0] and "the centre window is B" in calls[1][0] and calls[1][1]["task_class"] == "light"
    assert "window C of 3" in caplog.text                             # the letter, for the dev-run audit
    strip = Image.open(tmp_path / "parallax" / "scene_02.choices.jpg")
    assert strip.size == (3 * 288 + 2 * 16, 512 + parallax.LABEL)     # A, B, C side by side, letters above
    rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
    assert _red_columns(parallax._cover_crop(rgb, *OUT)) == 0         # the centred crop cuts the sign
    assert _red_columns(parallax._cover_crop(rgb, *OUT, seen[1])) >= (SIGN[1] - SIGN[0] - 4) * OUT[0] / cw
    # each tile is the window as the clip shows it: tile C holds the sign, tile B does not
    tiles = np.asarray(strip)[parallax.LABEL:]
    assert _red_columns(tiles[:, 2 * 304:]) > 0 and _red_columns(tiles[:, 304:592]) == 0


def test_the_question_names_the_centre_and_forbids_cutting_people_or_text(tmp_path, monkeypatch):
    p = tmp_path / "wide.jpg"
    Image.fromarray(np.random.default_rng(2).integers(40, 200, (300, 900, 3), dtype=np.uint8)).save(p)
    calls = _model(monkeypatch, "C")
    assert parallax.chosen_box(p, LINE, tmp_path / "s.jpg", 3) is not None
    assert "the centre window is C" in calls[0][0]                    # 5 windows
    system = beat_images.CROP_SYSTEM
    assert "centre window" in system and "face or body" in system and "readable text" in system


def test_a_cached_choice_costs_no_call_and_draws_nothing(tmp_path, monkeypatch):
    p = tmp_path / "road.jpg"
    _road(p)
    calls = _model(monkeypatch, "C")
    first = parallax.chosen_box(p, LINE, tmp_path / "s.jpg", 10)
    (tmp_path / "s.jpg").unlink()
    assert parallax.chosen_box(p, LINE, tmp_path / "s.jpg", 10) == first and len(calls) == 1
    assert not (tmp_path / "s.jpg").exists()
    parallax.chosen_box(p, "Another line entirely.", tmp_path / "s.jpg", 11)
    assert len(calls) == 2                                            # keyed by the line too


def test_no_answer_keeps_the_centred_crop_and_an_outage_stops_the_looks(tmp_path, monkeypatch):
    photos = []
    for k in range(4):
        p = tmp_path / f"road{k}.jpg"
        Image.fromarray(np.roll(_road(), 7 * k, axis=0)).save(p, quality=95)
        photos.append(p)
    calls = _model(monkeypatch, fail=True)
    seen = _render(monkeypatch)
    parallax.render_scenes(photos, [2.0] * 4, tmp_path / "parallax", 0.4, lines=[LINE] * 4)
    assert seen == [None] * 4 and len(calls) == parallax.CROP_FAILS_MAX   # then the centre, unasked
    assert not beat_images.CROP_CHOICE_FILE.exists()                  # a failure is never kept
    calls.clear()
    assert parallax.chosen_box(photos[0], LINE, tmp_path / "s.jpg", 1, {"waited": parallax.CROP_WAIT_MAX}) is None
    assert calls == []                                                # the render's wait is spent
    monkeypatch.setattr(free_llm, "ready", lambda: False)             # offline: no call and no strip
    assert parallax.chosen_box(photos[0], LINE, tmp_path / "t.jpg", 1) is None
    assert calls == [] and not (tmp_path / "t.jpg").exists()


def test_a_later_render_supersedes_the_earlier_none_findings():
    import main
    import inspect
    src = inspect.getsource(main.PipelineCoordinator._render_approve_publish)
    at = src.index("render_parallax(")
    assert 'improve.supersede("crop_choice"' in src[:at][-600:]       # closed before each render's own choices


@pytest.mark.parametrize("size,sky", [((W, H), False), ((W, H), True), ((400, 900), False)])
def test_without_a_box_the_crop_is_byte_identical_to_before(size, sky):
    rng = np.random.default_rng(7)
    rgb = (rng.random((size[1], size[0], 3)) * 160 + 40).astype("uint8")
    if sky:                                     # a flat sky over a busy foreground: the zoomed branch
        rgb[:int(size[1] * 0.5)] = (120, 160, 210)
    assert np.array_equal(parallax._cover_crop(rgb, *OUT, None), _base_crop(rgb, *OUT))
    assert np.array_equal(parallax.repeat_crop(rgb, *OUT, 0, None), _base_crop(rgb, *OUT))


def test_none_fits_is_filed_as_a_picture_finding(tmp_path, monkeypatch):
    p = tmp_path / "road.jpg"
    _road(p)
    _model(monkeypatch, "none")
    noted = []
    monkeypatch.setattr(improve, "note", lambda klass, detail, source="pipeline": noted.append((klass, detail, source)))
    assert parallax.chosen_box(p, LINE, tmp_path / "s.jpg", 10) is None
    [(klass, detail, source)] = noted
    assert klass == "video.picture_relevance" and source == "crop_choice"
    assert detail.startswith("beat 10: ") and "road.jpg" in detail


def test_a_trusted_region_wins_over_the_models_choice(tmp_path, monkeypatch):
    p = tmp_path / "road.jpg"
    _road(p)
    calls = _model(monkeypatch, "A")
    _reviewed(monkeypatch, p, [0.735, 0.3, 0.882, 0.7])
    assert parallax.chosen_box(p, LINE, tmp_path / "s.jpg", 10) == [0.735, 0.3, 0.882, 0.7] and calls == []
    rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
    assert _red_columns(parallax._cover_crop(rgb, *OUT, [0.735, 0.3, 0.882, 0.7])) > 0


def test_a_region_too_wide_to_fit_keeps_the_most_of_it():
    rgb = _road()
    cw = int(H * OUT[0] / OUT[1])
    for box in ([0.05, 0.1, 0.95, 0.9], [0.45, 0.1, 1.0, 0.9], [0.0, 0.1, 0.6, 0.9]):
        x0 = parallax._place((W - cw) // 2, cw, W, box, 0)
        assert box[0] * W - 1 <= x0 and x0 + cw <= box[2] * W + 1   # the window lies wholly on the region
        want = cv2.resize(rgb[:, x0:x0 + cw], OUT, interpolation=cv2.INTER_LANCZOS4)
        assert np.array_equal(parallax._cover_crop(rgb, *OUT, box), want)
    assert parallax._place(0, 300, 1000, [0.9, 0, 1.0, 1], 0) == 700  # one that fits is held inside the picture
