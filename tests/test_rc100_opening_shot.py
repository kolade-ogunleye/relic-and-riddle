"""rc100: a Reel opens on a photo that fills the 9:16 frame with its subject large (a run on Monte Albán opened on a
wide landscape between black bars). Photos and looks here are test data."""
import json
from pathlib import Path

import pytest
from PIL import Image

from src import config, opening_shot as op, parallax, photo_focus, scene_planner as sp

WIDE, WIDER, PLAIN = "Wide view of the site.", "Wide aerial overview of the site.", "Shows the site."
LARGE, SMALL = [0.35, 0.2, 0.65, 0.9], [0.4, 0.45, 0.6, 0.55]


@pytest.fixture
def looks(monkeypatch):
    """What the look says of each photo, by its name; the photos asked about."""
    said: dict[str, dict] = {}
    asked: list[str] = []

    def of(path, ask=True, title=""):
        name = Path(path).name
        if name in asked or not ask:
            return said.get(name) if name in asked else None
        asked.append(name)
        return said.get(name)
    monkeypatch.setattr(photo_focus, "of", of)
    monkeypatch.setattr(parallax, "chosen_box", lambda *a, **k: None)
    said_of = {"said": said, "asked": asked}
    return said_of


def _look(box, parts=()):
    return {"heads": [], "parts": list(parts), "telling": {"name": "pyramid", "box": box}}


def _pool(folder: Path, looks, rows):
    """Photos (name, what its record says, the subject's box or None: nobody could look, size)."""
    images = []
    for name, reason, box, size in rows:
        Image.effect_noise(size, 40).convert("RGB").save(folder / name)
        images.append({"file": name, "title": name, "width": size[0], "height": size[1], "vision_review": {
            "shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None, "reason": reason}})
        if box:
            looks["said"][name] = _look(box)
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    sp._folder_credits.cache_clear()
    return [folder / r[0] for r in rows]


BIG = (2800, 2100)
LARGER = [0.32, 0.05, 0.68, 0.95]


def _open(planned, stills, line="How was it built?"):
    return sp.open_on_scale([planned, stills[-1]], stills, None, op.judge_for(line, "The Site"))[0].name


def test_the_widest_view_wins_only_among_photos_that_open_well(tmp_path, looks):
    stills = _pool(tmp_path, looks, [("widest.jpg", WIDER, SMALL, BIG), ("wide.jpg", WIDE, LARGER, BIG),
                                     ("plain.jpg", PLAIN, LARGE, BIG), ("last.jpg", PLAIN, LARGE, BIG)])
    assert sp.open_on_scale([stills[2]], stills)[0] == stills[0]        # as a carousel still does
    assert _open(stills[2], stills) == "wide.jpg"
    assert op.judge(stills[0]).why == "its subject takes 7% of the frame"


def test_a_small_planned_opening_gives_way_and_with_none_that_opens_well_the_plan_stands(tmp_path, looks):
    stills = _pool(tmp_path, looks, [("small.jpg", PLAIN, SMALL, BIG), ("large.jpg", PLAIN, LARGE, BIG),
                                     ("last.jpg", PLAIN, SMALL, BIG)])
    assert _open(stills[0], stills) == "large.jpg"
    looks["said"]["large.jpg"] = _look(SMALL)
    assert _open(stills[0], stills) == "small.jpg"


def test_an_enlarged_or_low_photo_does_not_open(tmp_path, looks):
    low, sharp = (1600, 1200), BIG
    stills = _pool(tmp_path, looks, [("low.jpg", WIDER, LARGE, low), ("plain.jpg", PLAIN, LARGE, sharp),
                                     ("enlarged.jpg", WIDER, LARGE, sharp)])
    from src.lineage import record_derived
    assert _open(stills[1], stills[:2]) == "plain.jpg"
    assert op.judge(stills[2]).opens
    record_derived(stills[2], [stills[0]], "upscale")
    assert op.judge(stills[2]).opens is False and "low.jpg" not in looks["asked"]   # no look is spent on it


def test_nobody_could_look_leaves_the_planners_choice(tmp_path, looks):
    stills = _pool(tmp_path, looks, [("wide.jpg", WIDER, None, BIG), ("plain.jpg", PLAIN, None, BIG)])
    assert _open(stills[1], stills) == "plain.jpg"


def test_the_looks_for_one_opening_are_bounded(tmp_path, looks):
    stills = _pool(tmp_path, looks, [(f"{i:02d}.jpg", PLAIN, SMALL, BIG) for i in range(op.PHOTOS_MOST + 4)])
    assert _open(stills[0], stills) == "00.jpg" and len(looks["asked"]) == op.PHOTOS_MOST


def test_a_subject_the_frame_cuts_is_not_shown_large_unless_it_runs_across():
    size, window = (1000, 1000), (0.0, 0.0, 500.0, 900.0)
    assert op._share([0.3, 0.1, 0.9, 0.8], window, size) == 0.0        # half of it is outside
    assert op._share([0.0, 0.1, 1.0, 0.8], window, size) == pytest.approx(0.7 * 1000 / 900, rel=0.01)
    assert op._share([0.1, 0.1, 0.4, 0.8], window, size) > op.SHARE_MIN


def test_the_opening_never_puts_a_wide_named_part_between_bars(tmp_path, monkeypatch):
    """The run's own case: the line said "mountain", a ridge as wide as the picture stood behind the site."""
    photo = tmp_path / "site.jpg"
    Image.effect_noise(BIG, 40).convert("RGB").save(photo)
    ridge = {"name": "mountain", "box": [0.0, 0.4, 1.0, 0.5]}
    monkeypatch.setattr(photo_focus, "of", lambda *a, **k: _look(LARGE, [ridge]))
    line = "How did builders sculpt a mountain?"
    _, later = parallax.framed(photo, line, "", "push", 0, lambda: None)
    _, first = parallax.framed(photo, line, "", parallax.HOOK_PRESET, 0, lambda: None)
    assert later and later["ground"]                  # as every other shot shows it
    assert not (first and first["ground"])
    assert op.judge(photo, line).opens


def test_only_a_reel_is_judged(tmp_path, looks, monkeypatch):
    """plan_scenes judges its opening when it is told the topic's title (a Reel); a carousel's plan is as before."""
    stills = _pool(tmp_path, looks, [("widest.jpg", WIDER, SMALL, BIG), ("plain.jpg", PLAIN, LARGE, BIG)])
    monkeypatch.setattr(sp.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(sp, "claude_available", lambda: False)
    monkeypatch.setattr(sp, "caption_order", lambda beats, photos: [1, 0])
    beats = [{"start": 3.0 * i, "end": 3.0 * i + 3, "text": f"Line {i}."} for i in range(2)]
    assert sp.plan_scenes(beats, stills)[0][0].name == "widest.jpg"
    assert sp.plan_scenes(beats, stills, title="The Site")[0][0].name == "plain.jpg"
    assert config.VIDEO_HEIGHT > config.VIDEO_WIDTH


def test_a_good_planned_photo_gives_way_only_to_one_that_shows_the_subject_larger(tmp_path, looks):
    """Review of rc100: a close planned photo gave way to a wide one whose subject took a fifth of the frame."""
    stills = _pool(tmp_path, looks, [("wide.jpg", WIDER, [0.4, 0.3, 0.6, 0.75], BIG), ("close.jpg", PLAIN, LARGER, BIG),
                                     ("last.jpg", PLAIN, LARGE, BIG)])
    assert op.judge(stills[0]).opens and _open(stills[1], stills) == "close.jpg"
    looks["said"]["close.jpg"] = _look([0.4, 0.3, 0.6, 0.72])          # as good a photo, its subject a little smaller
    looks["said"]["wide.jpg"] = _look(LARGER)
    assert _open(stills[1], stills) == "wide.jpg"


def _seen(share, whole=False):
    return op.Verdict(True, "", share, False, whole)


def test_past_a_size_both_subjects_are_large_and_the_wider_view_wins():
    """Second look at rc100: 63% of the frame against 77% kept a close photo in front of the view of the place."""
    assert op._better(_seen(0.63), _seen(0.77)) and op._better(_seen(0.6), _seen(1.0))
    assert op._better(_seen(0.4), _seen(0.4)) and not op._better(_seen(0.4), _seen(0.71))
    assert not op._better(_seen(0.59), _seen(0.6))


def test_a_whole_subject_before_one_the_frame_cuts_is_an_option_that_is_off(monkeypatch):
    whole, cut = _seen(0.4, True), _seen(0.71)
    assert op.WHOLE_BEATS_CUT is False and not op._better(whole, cut)
    monkeypatch.setattr(op, "WHOLE_BEATS_CUT", True)
    assert op._better(whole, cut) and not op._better(cut, whole)
    assert op._shown([0.4, 0.4, 0.6, 0.6], (0, 0, 1000, 1000), (1000, 1000)) == (pytest.approx(0.04), True)
    share, all_of_it = op._shown([-0.0, 0.2, 1.0, 0.8], (300, 0, 700, 1000), (1000, 1000))
    assert share == pytest.approx(0.6) and not all_of_it


@pytest.mark.parametrize("title", ["File:Old map of the site 1705.jpg", "File:Manuscript page 12.jpg"])
def test_a_map_or_a_scanned_sheet_comes_last_and_never_before_a_planned_photo(tmp_path, looks, title):
    stills = _pool(tmp_path, looks, [("sheet.jpg", WIDER, LARGER, BIG), ("photo.jpg", PLAIN, SMALL, BIG),
                                     ("other.jpg", PLAIN, LARGE, BIG)])
    record = json.loads((tmp_path / "credits.json").read_text(encoding="utf-8"))
    record["images"][0]["title"] = title
    (tmp_path / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    sp._folder_credits.cache_clear()
    assert op.judge(stills[0]).opens and op.judge(stills[0]).drawn
    assert _open(stills[1], stills) == "other.jpg"                     # a photograph, though its record is not wide
    looks["said"]["other.jpg"] = _look(SMALL)
    assert _open(stills[1], stills) == "photo.jpg"                     # the planned one stands, small as it is
    weak = tmp_path / "found" / "line.jpg"                             # a photo found for one line may not open
    weak.parent.mkdir()
    (weak.parent / "credits.json").write_text(json.dumps({"images": [{"file": "line.jpg"}]}), encoding="utf-8")
    Image.effect_noise(BIG, 40).convert("RGB").save(weak)
    assert _open(weak, stills) == "sheet.jpg"                          # with no photograph that can, the sheet does


def test_the_window_that_is_rendered_is_the_one_judged(tmp_path, monkeypatch):
    """Two towers, one on each side: the window the look chooses for the line decides what the opening shows."""
    photo = tmp_path / "towers.jpg"
    Image.effect_noise((3600, 2100), 40).convert("RGB").save(photo)
    left = {"heads": [], "parts": [], "telling": {"name": "tower", "box": [0.02, 0.1, 0.3, 0.9]}}
    monkeypatch.setattr(photo_focus, "of", lambda *a, **k: left)
    asked = []
    chosen = {"box": None}
    monkeypatch.setattr(parallax, "chosen_box", lambda p, line, *a, **k: asked.append(line) or chosen["box"])
    assert op.judge(photo, "The left tower.").opens and asked == ["The left tower."]
    chosen["box"] = [0.67, 0.0, 1.0, 1.0]                              # the look chose the right side for its line
    assert op.judge(photo, "The right tower.").opens is False
