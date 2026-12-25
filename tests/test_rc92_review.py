"""rc92 graphics: the independent review's findings, each held by a test that failed before its fix."""
import json
from pathlib import Path

import pytest
from PIL import Image

from src import beat_cues, graphic_match, graphics, map_card, multi_format, scene_planner

TURKEY = {"label": "Derinkuyu", "country": "Turkey", "lat": 38.37, "lon": 34.73, "approximate": False}


def said(text: str, start: float = 0.0, step: float = 0.4) -> list[dict]:
    return [{"word": w, "start": round(start + k * step, 3), "dur": step - 0.05} for k, w in enumerate(text.split())]


@pytest.fixture
def small_world(monkeypatch):
    from surface_registry import _synthetic_geo
    for mod, name, value in _synthetic_geo():
        monkeypatch.setattr(mod, name, value)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


# ------------------------------------------------------------------------------------- 1. the carousel's map slide
def test_the_map_slide_draws_the_locator_never_the_reels_card(tmp_path, monkeypatch, small_world):
    """The slide is cut about a pin at the poster's centre with its name over it: the Reel's card cut its name off."""
    clip = tmp_path / "graphics" / "graphic_map.mp4"
    with graphics.poster_only():
        graphics.render_map(TURKEY, clip, 1080, 1920)
    reel = clip.with_suffix(".jpg")
    assert json.loads(Path(f"{clip}.layout.json").read_text("utf-8"))["form"] == "card" and graphics.poster_current(reel)
    Path(f"{clip}.lineage.json").write_text(json.dumps({"settings": {"inputs": {"place": TURKEY}}}), "utf-8")
    kind, poster = multi_format.diagram_poster(tmp_path)
    assert (kind, poster) == ("map", reel)
    slide, why = multi_format.current_poster(tmp_path, poster, {})
    assert slide is not None and slide != reel and "redrawn" in why
    drawn = slide.with_suffix(".mp4")
    assert json.loads(Path(f"{drawn}.layout.json").read_text("utf-8")).get("form") != "card"
    assert Path(f"{drawn}{graphics.LABEL_MASKS}").is_file()                   # the slide measures its labels again
    with Image.open(slide) as im:
        assert im.size == (1080, 1920)
    monkeypatch.setattr(graphics, "render_locator", lambda *a, **k: pytest.fail("drawn once, then kept"))
    assert multi_format.current_poster(tmp_path, poster, {})[0] == slide


# --------------------------------------------------------------------------- 9. a stored poster and the code that drew it
def test_every_module_that_draws_a_graphic_is_in_its_stamp(monkeypatch):
    here = Path(graphics.__file__).parent
    whole = graphics.drawing_code.__wrapped__()
    read = Path.read_bytes
    for name in ("map_card.py", "map_layers.py", "calm_place.py", "beat_cues.py", "number_card.py", "span_card.py"):
        monkeypatch.setattr(Path, "read_bytes", lambda f, n=name: read(f) + (b"#" if f == here / n else b""))
        assert graphics.drawing_code.__wrapped__() != whole, name
