"""rc104: a photograph fills the 9:16 frame on every beat; only a head no covering window can hold is shown as a
band on the plain ground.

The six spans are the band clips recorded in production composition records (full_image_spans) with their beat's line
and the topic's title as recorded. Their photographs and the look's answers were not recorded with the runs: the wide
named part is test data, sized so that rc103 put each of them on a band."""
import cv2
import numpy as np
import pytest
from PIL import Image

from src import config, parallax, photo_focus as pf, picture_qa
from src.image_presentation import full_image_spans

MOVES = [m for m in parallax.PRESETS if m != parallax.MACRO]
# (run, span in s, the beat's line, the topic's title, the part the look named, its box)
SPANS = [
    ("ob", (24.8, 29.5), "tons. Near a major fracture, carvers drew a red circle with a line",
     "The Unfinished Obelisk of Aswan", "obelisk", (0.0, 0.3, 1.0, 0.7)),
    ("ob2", (33.9, 37.6), "carvers drew a red circle with a line and a red star shape,",
     "The Unfinished Obelisk of Aswan", "obelisk", (0.3, 0.2, 0.72, 0.8)),
    ("ob2", (40.8, 45.5), "and the obelisk was abandoned. It still lies in the granite where the carvers left it.",
     "The Unfinished Obelisk of Aswan", "obelisk", (0.0, 0.3, 1.0, 0.7)),
    ("ob3", (9.8, 12.7), "of granite. By one estimate, the stone is",
     "The Unfinished Obelisk of Aswan", "obelisk", (0.28, 0.2, 0.72, 0.8)),
    ("san3", (2.9, 6.0), "including bronzes, lay buried at Sanxingdui,",
     "The Sanxingdui Bronzes", "bronzes", (0.28, 0.1, 0.72, 0.9)),
    ("baal2", (21.9, 27.0), "above a larger block weighing an estimated 1,650 metric",
     "The Giant Stones of Baalbek", "block", (0.1, 0.3, 0.9, 0.8)),
]


def _photo(path, size=(3000, 2000), seed=1):
    rng = np.random.default_rng(seed)
    small = (rng.random((size[1] // 10, size[0] // 10, 3)) * 160 + 40).astype("uint8")
    Image.fromarray(small).resize(size).save(path, quality=90)
    return path


def _focus(heads=(), parts=()):
    return {"v": pf.VERSION, "heads": [{"name": "the statue's head", "box": list(b)} for b in heads],
            "parts": [{"name": n, "box": list(b)} for n, b in parts], "telling": None}


@pytest.fixture
def look(monkeypatch):
    said = {}
    monkeypatch.setattr(pf, "of", lambda *a, **k: said.get("focus"))
    return said


@pytest.mark.parametrize("run, span, line, title, part, box", SPANS, ids=[f"{s[0]}-{s[1][0]}" for s in SPANS])
def test_the_recorded_band_clips_fill_the_frame(tmp_path, look, run, span, line, title, part, box):
    photo = _photo(tmp_path / "wide.jpg")
    look["focus"] = _focus(parts=[(part, box)])
    assert pf.holds(look["focus"], line, title)[0]["kind"] == "named"      # the line or the title names the part
    views = [parallax.framed(photo, line, title, move, 0, lambda: None)[1] for move in MOVES]
    held = [h for h in pf.holds(look["focus"], line, title) if h["kind"] != "telling"]     # a held shot's own path
    views.append(parallax.view_for(photo, line, title, parallax.MACRO, 0, None, held, look["focus"]))
    assert [bool(v and v["ground"]) for v in views] == [False] * len(views)


def test_a_head_no_window_can_hold_keeps_its_band_on_every_beat(tmp_path, look):
    photo = _photo(tmp_path / "close.jpg")
    head = (0.05, 0.15, 0.95, 0.85)
    look["focus"] = _focus(heads=[head], parts=[("statue", (0.0, 0.0, 1.0, 1.0))])
    for move in MOVES:
        view = parallax.framed(photo, "Who broke the statue?", "", move, 0, lambda: None)[1]
        assert view and view["ground"] and view["kind"] == "head", move
        assert 0 < view["ground"] < config.VIDEO_HEIGHT


def test_a_named_part_with_a_head_falls_to_the_head_not_to_a_band(tmp_path, look):
    """The part the line names is too wide for any window; the head beside it fits one: the head, filling the frame."""
    photo = _photo(tmp_path / "wide.jpg")
    look["focus"] = _focus(heads=[(0.45, 0.2, 0.6, 0.5)], parts=[("wall", (0.0, 0.6, 1.0, 0.9))])
    for move in MOVES:
        view = parallax.framed(photo, "Who built the wall?", "", move, 0, lambda: None)[1]
        assert not (view and view["ground"]), move


def test_the_band_of_a_head_is_measured_for_bars_and_has_none(tmp_path, look, monkeypatch):
    """The ground is the house ink, not padding: the bar check reads the clip like any other and finds nothing."""
    monkeypatch.setattr(parallax, "chosen_box", lambda *a, **k: None)
    photo = _photo(tmp_path / "close.jpg")
    look["focus"] = _focus(heads=[(0.05, 0.15, 0.95, 0.85)])
    out = parallax.render_scenes([photo], [1.5], tmp_path / "px", 0.0, lines=["x"])
    frame = cv2.VideoCapture(str(out[0])).read()[1]
    assert frame[5].std(axis=0).max() < 3 and frame[960].std() > 10     # plain ground above, the picture in the band
    assert full_image_spans([out[0]], [0.0], [1.5]) == []
    bars = next(c for c in picture_qa.measure(out[0])["checks"] if c["name"] == "picture_bars")
    assert bars["status"] == "pass" and "not checked" not in bars["detail"]
