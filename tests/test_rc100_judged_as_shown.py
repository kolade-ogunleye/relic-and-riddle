"""rc100: the release gate judges the graphics that go out: those the rendered video shows and the one its carousel may
show. A drawing the plan did not use blocks nothing; one that is shown is judged as before."""
import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from src import colour_vision, figure_gate, graphic_repair, release
from src.video_qa import graphic_contrast_problems


def _graphic(folder: Path, name: str, text: str = "SAID", ratio: float = 9.0):
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / f"{name}.mp4"
    clip.write_bytes(name.encode())
    Image.new("RGB", (60, 60), (20, 20, 20)).save(folder / f"{name}.jpg")
    (folder / f"{name}.mp4.contrast.json").write_text(json.dumps(
        {"clip": clip.name, "elements": [{"name": "figure", "text": text, "graded": ratio}]}), encoding="utf-8")
    return clip


def _master(run: Path, scenes, **more):
    master = run / "site_master.mp4"
    master.write_bytes(b"the video")
    (run / "site_master.composition.json").write_text(json.dumps(
        {"master_sha256": hashlib.sha256(b"the video").hexdigest(), "scenes": {str(s): "x" for s in scenes}, **more}),
        encoding="utf-8")
    return master


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(colour_vision, "check", lambda p, accent=None: {
        "pairs": [{"pair": ("gold", "accent"), "pass": False, "de00": {"protanopia": 3.0},
                   "worst_vision": "protanopia"}],
        "nontext": []})
    colour_vision._CACHE.clear()
    return tmp_path


def _found(run: Path) -> tuple[list[str], list[str], list[str]]:
    faults = figure_gate.check_run(run, {"narration_script": "It is 100 feet tall."})
    return ([c["status"] for c in release._colour_vision_checks(run)], graphic_contrast_problems(run / "graphics"),
            [f for f in faults["faults"] + faults["unrecorded"] if "graphics/" in f])


def test_a_drawing_the_video_does_not_show_blocks_nothing(run):
    _graphic(run / "graphics", "graphic_numbers", "900 FEET", 1.2)
    colour, contrast, figures = _found(run)            # no video yet: every drawing is judged
    assert colour == ["fail"] and contrast and figures
    _master(run, [run / "parallax" / "scene_01.mp4"])
    assert _found(run) == ([], [], [])


def test_a_drawing_the_video_shows_is_judged_as_before(run):
    clip = _graphic(run / "graphics", "graphic_numbers", "900 FEET", 1.2)
    before = _found(run)
    _master(run, [clip])
    assert _found(run) == before and before[0] == ["fail"] and before[1] and before[2]


def test_a_drawing_made_again_for_its_beat_is_judged_in_place_of_the_first(run):
    _graphic(run / "graphics", "graphic_numbers", "900 FEET", 1.2)
    again = _graphic(run / "graphics" / "retimed", "graphic_numbers.beat2", "100 FEET", 9.0)
    _master(run, [again])
    colour, contrast, figures = _found(run)
    assert colour == ["fail"] and contrast == [] and figures == []       # the shown one's colours are still judged
    _graphic(run / "graphics" / "retimed", "graphic_numbers.beat2", "700 FEET", 1.1)
    _, contrast, figures = _found(run)
    assert "graphic_numbers.beat2.mp4" in contrast[0] and "graphic_numbers.beat2" in figures[0]


def test_the_drawing_a_carousel_may_show_is_judged(run):
    _graphic(run / "graphics", "graphic_map", "MAP", 1.2)
    _graphic(run / "graphics", "graphic_numbers", "900 FEET", 1.2)
    _master(run, [run / "parallax" / "scene_01.mp4"])
    (run / "carousel_plan.json").write_text("{}", encoding="utf-8")
    assert graphic_repair.used_clips(run) == {"graphic_map.mp4"}
    colour, contrast, figures = _found(run)
    assert colour == ["fail"] and len(contrast) == 1 and "graphic_map" in contrast[0] and figures == []


def test_the_opening_card_and_design_cards_count_as_shown(run):
    cards = run / "graphics" / "design_cards"
    _master(run, ["a.mp4"], design_cards={str(cards / "card_fact.mp4"): "x"},
            opening_card={"asset": str(cards / "card_hook.mp4")})
    assert graphic_repair.used_clips(run) == {"design_cards/card_fact.mp4", "design_cards/card_hook.mp4"}


@pytest.mark.parametrize("broken", ["other bytes", "no scenes", "unreadable", "no master"])
def test_a_record_that_does_not_belong_to_the_video_hides_nothing(run, broken):
    _graphic(run / "graphics", "graphic_numbers", "900 FEET", 1.2)
    master = _master(run, [] if broken == "no scenes" else ["a.mp4"])
    if broken == "other bytes":
        master.write_bytes(b"another video")
    elif broken == "unreadable":
        (run / "site_master.composition.json").write_text("{", encoding="utf-8")
    elif broken == "no master":
        master.unlink()
    colour, contrast, figures = _found(run)
    assert colour == ["fail"] and contrast and figures


@pytest.mark.parametrize("folder", ["graphics", "graphics/retimed"])
@pytest.mark.parametrize("gone, why", [(".mp4.contrast.json", "no layout record"), (".jpg", "no poster")])
def test_a_shown_graphic_that_cannot_be_judged_is_not_passed(run, folder, gone, why):
    """Review of rc100: a drawing made again for its beat, with no record of its text, was judged by nobody."""
    clip = _graphic(run / folder, "graphic_numbers.beat2" if "retimed" in folder else "graphic_numbers", "100 FEET")
    _master(run, [clip])
    said = {"narration_script": "It is 100 feet tall."}
    assert figure_gate.release_check(run, said)[0] == "pass"
    clip.with_name(clip.name.removesuffix(".mp4") + gone).unlink()
    status, rows = figure_gate.release_check(run, said)
    assert status == "needs_review" and len(rows) == 1 and folder in rows[0] and why in rows[0]
