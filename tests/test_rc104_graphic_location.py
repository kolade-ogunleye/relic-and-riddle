"""Place each colour warning on the measured drawing, including redraws that share identical pixels."""

import json

import pytest

from src import colour_vision, graphic_repair, release, review_card
from src.carousel_lazy import STAGE
from src.multi_format import CAROUSEL_DIAGRAM
from tests.test_rc100_judged_as_shown import _graphic, _master


@pytest.fixture
def measured(tmp_path, monkeypatch):
    calls = []

    def measure(path, accent):
        calls.append(path)
        return {"pairs": [], "nontext": [{"meets": False, "mark": "gold", "worst_vision": "tritanopia",
                                          "contrast": {"tritanopia": 1.41}}]}

    monkeypatch.setattr(colour_vision, "_CACHE", {})
    monkeypatch.setattr(colour_vision, "check", measure)
    return calls


def test_a_redraw_uses_the_masters_frames_and_the_original_uses_only_its_own_slide(tmp_path, measured):
    original = _graphic(tmp_path / "graphics", "graphic_map")
    redrawn = _graphic(original.parent / "retimed", "graphic_map.beat4")
    stage = tmp_path / STAGE
    stage.mkdir()
    (stage / CAROUSEL_DIAGRAM).write_text(json.dumps({"index": 2, "poster": str(original.with_suffix(".jpg"))}))
    master = _master(tmp_path, [redrawn], scene_frames=[[str(redrawn), 401, 541]])
    check, note = release._colour_vision_checks(tmp_path, release._bound_composition(master))
    assert len(measured) == 1 and len(check["graphics"]) == 2
    assert check["status"] == note["status"] == "pass" and note["note"] and note["minor"]
    assert "graphic_map.beat4.jpg" in note["detail"]
    text = " ".join(review_card.check_notes([note]))
    assert text.count("1.41:1 under tritanopia") == 2
    assert "map graphic (video 13.37–18.03 s)" in text and "map graphic (carousel plan, slide 3)" in text
    assert "graphic_map" not in text and ".jpg" not in text
    master.write_bytes(b"another edit")
    _, stale = release._colour_vision_checks(tmp_path, release._bound_composition(master))
    assert "13.37" not in stale["detail"] and "carousel plan, slide 3" in stale["detail"]


def test_a_missing_record_does_not_invent_a_place(tmp_path, measured):
    _graphic(tmp_path / "graphics", "graphic_map")
    _, note = release._colour_vision_checks(tmp_path)
    assert "map graphic (placement unverified)" in " ".join(review_card.check_notes([note]))
    assert note["status"] == "pass" and "1.41:1 under tritanopia" in note["detail"]


def test_the_redraw_name_cannot_rewrite_a_link_or_a_commons_title():
    from src.asset_names import operator_text

    link = '<a href="https://example.invalid/graphic_map.beat4.jpg">File:graphic_map.beat4.jpg</a>'
    assert operator_text(link) == link
    assert release.check_problems({"name": "graphic_contrast", "detail": link}) == [link]


def test_the_blocking_colour_check_keeps_both_video_appearances(tmp_path, monkeypatch):
    monkeypatch.setattr(colour_vision, "_CACHE", {})
    monkeypatch.setattr(colour_vision, "check", lambda *args: {
        "pairs": [{"pair": ["gold", "accent"], "pass": False, "de00": {"protanopia": 3.0},
                   "worst_vision": "protanopia"}], "nontext": []})
    clip = _graphic(tmp_path / "graphics", "graphic_map")
    portable = str(clip).replace("/", "\\")
    master = _master(tmp_path, [clip], scene_frames=[[portable, 120, 240], [portable, 960, 990]])
    check, = release._colour_vision_checks(tmp_path, release._bound_composition(master))
    assert check["status"] == "fail" and "3.0 dE00 apart" in check["detail"]
    assert "video 4.00–8.00 s, video 32.00–33.00 s" in check["detail"]


def test_invalid_placements_and_a_different_graphic_cannot_supply_the_time(tmp_path):
    source = "graphics/graphic_map.mp4"
    record = {"scenes": {source: "x"}, "scene_frames": [[source, 10, 2], [source, True, 7], [],
                               ["other/graphic_map.mp4", 0, 17],
                               ["graphics/retimed/graphic_map.mp4", 5, 12]]}
    (tmp_path / CAROUSEL_DIAGRAM).write_text('{"index":false,"poster":"graphics/graphic_map.jpg"}')
    assert graphic_repair.graphic_location(tmp_path, "graphic_map.mp4", record) == "placement unverified"


@pytest.mark.parametrize("bad", ["graphics/.", "graphics/graphic_map.tmp", "graphics/graphic_map.mp4.invalid",
                                 "graphics/graphic_map.mp4.contrast.json", "graphics/graphic_map.mp4"])
def test_malformed_extra_rows_do_not_hide_a_valid_warning_or_invent_a_time(tmp_path, measured, bad):
    clip = _graphic(tmp_path / "graphics", "graphic_map")
    (tmp_path / CAROUSEL_DIAGRAM).write_text(json.dumps({"poster": bad, "index": 2}))
    (tmp_path / STAGE).mkdir()
    master = _master(tmp_path, [clip], scene_frames=[[bad, 12, 42], [str(clip), 12, 10**310], [str(clip), 90, 120]])
    _, note = release._colour_vision_checks(tmp_path, release._bound_composition(master))
    assert note["status"] == "pass" and "1.41:1 under tritanopia" in note["detail"]
    assert "(video 3.00–4.00 s)" in note["detail"]
