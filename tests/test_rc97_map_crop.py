"""rc97: over an old map the 9:16 frame is filled by the land the story is about (photo_focus.plan_map), and the look
at a map is asked for that land by the documentary's title. The look is stubbed. Each test fails without the change."""
import json

import numpy as np
import pytest
from PIL import Image

from src import config, free_llm, parallax, photo_focus as pf, picture_coverage as pc, scene_planner
from src import subject_region as sr

TITLE = "Why maps drew California as an island"
MOVES = list(parallax.PRESETS)
SIZE = (4000, 2600)


def _row(name, *box, **more):
    return {"name": name, "box": list(box), **more}


def _map(subject=(0.1, 0.3, 0.25, 0.7), parts=(), ornaments=(), drawing=(0.0, 0.0, 1.0, 1.0)):
    return {"v": pf.VERSION, "map": True, "heads": [], "drawing": _row("map", *drawing),
            "parts": [_row("California", *subject, subject=True), *parts], "ornaments": list(ornaments),
            "telling": _row("coast", 0.4, 0.3, 0.6, 0.6)}


@pytest.fixture
def picture(tmp_path):
    sr.clear_cache()
    rng = np.random.default_rng(3)
    small = (rng.random((SIZE[1] // 10, SIZE[0] // 10, 3)) * 160 + 40).astype("uint8")
    Image.fromarray(small).resize(SIZE).save(tmp_path / "01_commons.jpg", quality=88)
    (tmp_path / "credits.json").write_text(json.dumps({"images": [
        {"file": "01_commons.jpg", "title": "Map of North America, 1650", "license": "CC0"}]}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    yield tmp_path / "01_commons.jpg"
    sr.clear_cache()


def _view(photo, focus, line="", preset="push", monkeypatch=None):
    monkeypatch.setattr(pf, "of", lambda path, ask=True, title="": focus)
    return parallax.framed(photo, line, TITLE, preset, 0, lambda: pytest.fail("no look at windows for a map"))[1]


def _px(box):
    return [v * s for v, s in zip(box, SIZE * 2, strict=True)]


def _between(view):
    return [tuple(a + (b - a) * k / 10 for a, b in zip(view["start"], view["end"], strict=True)) for k in range(11)]


@pytest.mark.parametrize("preset", MOVES)
@pytest.mark.parametrize("land", [(0.0, 0.2, 0.15, 0.7), (0.1, 0.3, 0.3, 0.95), (0.8, 0.0, 0.98, 0.5)])
def test_the_titles_land_is_whole_in_a_frame_the_map_fills(picture, monkeypatch, preset, land):
    view = _view(picture, _map(land), preset=preset, monkeypatch=monkeypatch)
    assert view["name"] == "California" and view["ground"] is None
    tightest = 0.0
    for w in _between(view):
        assert w[0] >= -1e-6 and w[1] >= -1e-6 and w[2] <= SIZE[0] + 1e-6 and w[3] <= SIZE[1] + 1e-6
        assert (w[2] - w[0]) / (w[3] - w[1]) == pytest.approx(9 / 16)
        assert pf._share(_px(land), w) > 0.999
        tightest = max(tightest, w[3] - w[1])
    assert tightest == pytest.approx(SIZE[1])                 # as tall as the map
    assert view["start"] != view["end"]                       # never a still picture


@pytest.fixture
def sharp(picture, monkeypatch):
    """The same map from a scan sharper than the screen (two and a half source pixels a frame pixel)."""
    monkeypatch.setattr(pf, "picture_area", lambda im: (0.0, 0.0, float(im.width), float(im.height)))
    Image.open(picture).resize((7000, 4550)).save(picture, quality=80)
    return picture


def _shown(land, w, size=(7000, 4550)):
    k = 1080 / (w[2] - w[0])
    return [(land[0] * size[0] - w[0]) * k, (land[1] * size[1] - w[1]) * k, (land[2] * size[0] - w[0]) * k,
            (land[3] * size[1] - w[1]) * k]


@pytest.mark.parametrize("preset", ["push", "pull", "drift_left", "rise", "hook"])
@pytest.mark.parametrize("land", [(0.3, 0.2, 0.42, 0.4), (0.7, 0.6, 0.8, 0.75), (0.05, 0.1, 0.15, 0.45)])
def test_the_camera_goes_closer_to_a_small_land_on_a_sharp_scan(sharp, monkeypatch, preset, land):
    view = _view(sharp, _map(land), preset=preset, monkeypatch=monkeypatch)
    closest = min((view["start"], view["end"]), key=lambda w: w[2] - w[0])
    assert closest[2] - closest[0] >= 1080 - 1e-6
    for w in _between(view):
        x0, y0, x1, y1 = _shown(land, w)
        assert x0 >= 0 and x1 <= 1080 and y0 >= 0 and y1 <= 1130 + 1e-3      # whole, clear of the captions
        assert x1 - x0 <= 0.67 * 1080 + 1e-3 and y1 - y0 <= 0.7 * 1130 + 1e-3
    x0, y0, x1, y1 = _shown(land, closest)
    assert x1 - x0 >= 0.5 * 1080 or y1 - y0 >= 0.6 * 1130 or closest[3] - closest[1] == pytest.approx(0.3 * 4550)


def test_a_land_at_the_foot_of_a_map_stands_as_high_as_it_can(sharp, monkeypatch):
    land = (0.7, 0.8, 0.8, 0.95)
    close = _view(sharp, _map(land), monkeypatch=monkeypatch)
    tall = parallax.today_ends(*parallax._today(sharp, "push")[2:])
    assert _shown(land, close["end"])[1] < _shown(land, tall[0])[1] and pf._share(
        [v * s for v, s in zip(land, (7000, 4550) * 2, strict=True)], close["end"]) > 0.999


def test_a_land_cut_by_the_edge_or_wider_than_the_frame_keeps_its_surroundings(sharp, monkeypatch):
    for land in ((0.0, 0.3, 0.1, 0.5), (0.4, 0.85, 0.5, 1.0), (0.1, 0.4, 0.8, 0.5)):
        view = _view(sharp, _map(land), monkeypatch=monkeypatch, preset="drift_right")
        assert max(w[3] - w[1] for w in _between(view)) == pytest.approx(4550)


def test_no_push_takes_a_soft_scan_below_one_source_pixel(picture, monkeypatch):
    for preset in MOVES:
        view = _view(picture, _map((0.4, 0.3, 0.5, 0.6)), preset=preset, monkeypatch=monkeypatch)
        assert min(w[2] - w[0] for w in _between(view)) >= 1080 - 1e-6


def test_two_shots_in_a_row_over_one_map_are_two_windows(sharp, tmp_path, monkeypatch):
    from src.lineage import sidecar
    monkeypatch.setattr(pf, "of", lambda path, ask=True, title="": _map((0.3, 0.2, 0.42, 0.4)))
    out = parallax.render_scenes([sharp, sharp], [0.1, 0.1], tmp_path / "px", 0.0, exempt_indices=[1],
                                 lines=["One.", "Two."], title=TITLE)
    one, two = (json.loads(sidecar(c).read_text(encoding="utf-8"))["settings"]["view"] for c in out)
    assert pc.iou(one["end"], two["start"]) <= parallax.SAME_WINDOW
    assert two["holds"] == "California"                       # the land again, in the tall window


def test_the_line_comes_before_the_title_and_the_title_before_the_telling_part():
    focus = _map(parts=[_row("Gulf of California", 0.2, 0.4, 0.3, 0.7), _row("Mexico", 0.4, 0.6, 0.6, 0.9)],
                 ornaments=[_row("ship", 0.7, 0.7, 0.8, 0.8)])

    def first(line, focus=focus):
        return pf.map_holds(focus, line, TITLE)[0]["name"]
    assert first("Spain ruled Mexico.") == "Mexico" and first("A ship sailed north.") == "ship"
    assert first("They sailed the Gulf of California.") == "California"        # both whole names: the land leads
    assert first("California was cut off.") == "California" and first("The map was wrong.") == "California"
    assert first("Nobody checked.", {**focus, "parts": []}) == "coast"


def test_a_land_wider_than_the_window_is_gone_along_slowly_and_both_ways(picture, monkeypatch):
    wide = _map((0.1, 0.3, 0.9, 0.6))
    right = _view(picture, wide, preset="drift_right", monkeypatch=monkeypatch)
    left = _view(picture, wide, preset="drift_left", monkeypatch=monkeypatch)
    width = right["start"][2] - right["start"][0]
    way = right["end"][0] - right["start"][0]
    assert 0.25 * width < way <= pf.MAP_TRAVEL * width + 1e-6 and left["end"][0] < left["start"][0]
    assert width == pytest.approx(SIZE[1] * 9 / 16)


def test_an_ornament_is_left_whole_where_another_window_shows_the_land_as_well(picture, monkeypatch):
    land = (0.4, 0.3, 0.5, 0.6)
    free = _view(picture, _map(land), monkeypatch=monkeypatch)
    edge = free["start"][2] / SIZE[0]
    ship = _row("ship", edge - 0.04, 0.7, edge + 0.04, 0.8)
    assert pf.shown_cut(_px(ship["box"]), free["start"])
    kept = _view(picture, _map(land, ornaments=[ship]), monkeypatch=monkeypatch)
    assert kept["cuts"] == 0 and not any(pf.shown_cut(_px(ship["box"]), w) for w in (kept["start"], kept["end"]))
    assert all(pf._share(_px(land), w) > 0.999 for w in _between(kept))


def test_the_sheets_margins_stay_out_but_never_for_a_closer_look_than_todays(picture, monkeypatch):
    sheet = _view(picture, _map((0.2, 0.15, 0.3, 0.3), drawing=(0.05, 0.05, 0.95, 0.93)), monkeypatch=monkeypatch)
    assert sheet["start"][1] >= 0.05 * SIZE[1] - 1e-6 and sheet["start"][3] <= 0.93 * SIZE[1] + 1e-6
    strip = _view(picture, _map((0.2, 0.45, 0.3, 0.5), drawing=(0.05, 0.4, 0.95, 0.55)), monkeypatch=monkeypatch)
    rest = parallax._today(picture, "push")[2]
    assert min(w[2] - w[0] for w in _between(strip)) >= min((rest[2] - rest[0]) / 1.1, 1080) - 1e-6


# ---- the look
def _model(monkeypatch, is_map=True):
    asked = []

    def structured(system, content, schema, **kw):
        asked.append((schema.__name__, content[0]["text"], system))
        if schema is pf.MapLook:
            part = pf.Part(name="California", box=[300, 100, 700, 250])
            return pf.MapLook(is_map=is_map, drawing=pf.Part(name="map", box=[0, 0, 1000, 1000]), subject=[part],
                              parts=[pf.Part(name="Mexico", box=[600, 400, 900, 600])],
                              ornaments=[pf.Part(name="ship", box=[700, 700, 800, 800])], telling=part)
        return pf.Look(heads=[], parts=[], telling=pf.Part(name="wall", box=[300, 300, 600, 600]))
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "ready", lambda: True)
    monkeypatch.setattr(free_llm, "structured", structured)
    return asked


def test_a_map_is_looked_at_for_the_title_once_a_title(picture, monkeypatch):
    asked = _model(monkeypatch)
    got = pf.of(picture, title=TITLE)
    assert got == pf.of(picture, title=TITLE) and len(asked) == 1
    name, question, system = asked[0]
    assert name == "MapLook" and TITLE in question and "island" in system
    assert got["map"] and got["parts"][0] == {"name": "California", "box": [0.1, 0.3, 0.25, 0.7], "subject": True}
    pf.of(picture, title="The mapmaker of Mexico")            # another documentary asks for another land
    assert len(asked) == 2
    assert pf.doubt(picture, "The island is not shown.", TITLE)
    pf.of(picture, title=TITLE)
    assert len(asked) == 3 and "not shown" in asked[2][1]


def test_one_map_without_an_answer_never_stops_the_looks_of_the_run(picture, monkeypatch):
    asked = []

    def no_answer(*a, **k):
        asked.append(1)
        raise free_llm.LLMError("no answer")
    _model(monkeypatch)
    monkeypatch.setattr(free_llm, "structured", no_answer)
    monkeypatch.setattr(pf, "_outage", {"fails": 0, "until": 0.0})
    assert pf.of(picture, title=TITLE) is None and len(asked) == 1 and pf.can_ask()


def test_a_photo_that_only_has_a_map_in_it_and_any_other_photo_are_asked_as_before(picture, tmp_path, monkeypatch):
    asked = _model(monkeypatch, is_map=False)
    assert not pf.of(picture, title=TITLE).get("map") and [a[0] for a in asked] == ["MapLook", "Look"]
    pf.of(picture, title=TITLE)
    assert len(asked) == 2                                    # both answers are kept
    (picture.parent / "credits.json").write_text(json.dumps({"images": [
        {"file": "01_commons.jpg", "title": "Temple wall", "license": "CC0"}]}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    monkeypatch.setattr(pf, "CACHE_FILE", tmp_path / "other.json")
    pf.of(picture, title=TITLE)
    assert [a[0] for a in asked[2:]] == ["Look"]


def test_the_render_and_a_detail_crop_ask_for_the_titles_land(picture, tmp_path, monkeypatch):
    from src.lineage import sidecar
    asked = _model(monkeypatch)
    out = parallax.render_scenes([picture], [0.2], tmp_path / "px", 0.0, lines=["Nobody checked."], title=TITLE)
    view = json.loads(sidecar(out[0]).read_text(encoding="utf-8"))["settings"]["view"]
    assert view["holds"] == "California" and view["ground"] is None and [a[0] for a in asked] == ["MapLook"]
    _crop, box = pc.detail_crop(picture, tmp_path / "run", [], 9 / 16, min_width=300, title=TITLE)
    assert pf._share([0.1, 0.3, 0.25, 0.7], box) > 0.999 and len(asked) == 1
