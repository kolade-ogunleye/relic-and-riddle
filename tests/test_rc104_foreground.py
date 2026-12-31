"""Keep a named detail in view while removing a distracting foreground object."""
import json
from pathlib import Path

import pytest
from PIL import Image

from src import beat_images as bi
from src import config, image_presentation, lineage, picture_checks, scene_planner
from src import picture_coverage as pc
from tests.test_rc104_full_look import MINE, SUBJECT, plan, script

CLEAR = {"intruder": "none"}
PEOPLE = {"intruder": "visitors", "intruder_box": [300, 5, 800, 158], "needed_box": [281, 376, 634, 619]}
SHADOW = {"intruder": "photographer", "intruder_box": [847, 0, 1000, 514], "needed_box": [143, 300, 604, 727]}
BLOCKED = {"intruder": "vehicle", "intruder_box": [350, 200, 820, 656], "needed_box": [330, 280, 527, 532]}


@pytest.fixture(autouse=True)
def only_fixtures(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "FIT_CACHE_FILE", tmp_path / "decisions.json")
    for flag in ("PICTURE_VISION_CHECK", "PRE_RENDER_PICTURE_FIT"):
        monkeypatch.setattr(config, flag, True, raising=False)
    for flag in ("GENERATIVE_GAP_FILLING", "PICTURE_CASCADE"):
        monkeypatch.setattr(config, flag, False, raising=False)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 600)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(scene_planner, "_show_reference", lambda *a, **k: None)
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)
    monkeypatch.setattr(bi, "picture_look", lambda *a, **k: pytest.fail("unexpected request"))
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def photo(folder, name, box, size=(1080, 1920)):
    path = folder / (name + ".png")
    pic = Image.new("RGB", size, "green")
    if box:
        y, x, b, r = box["intruder_box"]
        pic.paste("red", (x * size[0] // 1000, y * size[1] // 1000, r * size[0] // 1000, b * size[1] // 1000))
    pic.save(path)
    return path


@pytest.mark.parametrize("damage", ["box", "kind", "role", "changed source", "essential", "sizing"])
def test_a_reused_view_still_has_the_same_pixels_and_source(tmp_path, monkeypatch, damage):
    from src import foreground, photo_focus

    beats = script(tmp_path, MINE)
    source = photo(tmp_path, "take", SHADOW)
    calls = provider(monkeypatch, {source: SHADOW})
    scenes, report = plan(tmp_path, beats, [source])
    record = pc.write(tmp_path, beats, scenes, report, SUBJECT)
    cleared, = foreground.render_frames(tmp_path, scenes, record)
    x, y, r, b = record["beats"][0]["foreground"]["pixels"]
    assert photo_focus.in_original(cleared, [(0, 0, 1, 1)])[0] == pytest.approx((x/1080, y/1920, r/1080, b/1920))
    if damage in ("box", "kind", "role"):
        path = lineage.sidecar(cleared)
        note = json.loads(path.read_text(encoding="utf-8"))
        if damage == "box":
            note["settings"]["pixels"] = [0, 0, 1080, 1920]
        elif damage == "kind":
            note["operation"] = "colour_balance"
        else:
            note["sources"][0]["kind"] = "lineage"
        path.write_text(json.dumps(note), encoding="utf-8")
    elif damage == "changed source":
        photo(tmp_path, "take", None)
    elif damage == "essential":
        image_presentation.designate(source, "Do not trim")
    else:
        monkeypatch.setattr(config, "VIDEO_WIDTH", 720)
    with pytest.raises(ValueError):
        foreground.render_frames(tmp_path, scenes, record)
    assert len(calls) == 1


def provider(monkeypatch, results):
    calls = []

    def respond(path, line, **kwargs):
        calls.append((path, kwargs["schema"], kwargs["ask"]))
        return {"checked": True, "shows": True, "burned_in_text": False, "reason": "Quarry.",
                "line": "fits", "cut_off": False, "something_to_see": True, **results[Path(path)]}

    monkeypatch.setattr(bi, "picture_look", respond)
    return calls


@pytest.mark.parametrize("look", [PEOPLE, SHADOW])
@pytest.mark.parametrize("detail", [False, True])
def test_clear_window_excludes_every_red_pixel_with_one_check(tmp_path, monkeypatch, look, detail):
    beats = script(tmp_path, MINE)
    source = photo(tmp_path, "original", look)
    placed = source
    if detail:
        placed = photo(tmp_path, "close", look)
        lineage.record_derived(placed, [source], pc.DETAIL_OPERATION, {"box": [0, 0, 1, 1]})
    calls = provider(monkeypatch, {placed: look})
    shown, report = plan(tmp_path, beats, [placed])
    assert len(calls) == 1 and "intruder" in calls[0][2] and "needed_box" in calls[0][2]
    assert calls[0][1] is (bi.DetailVerdict if detail else bi.LineVerdict)
    gate = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})
    assert gate["ok"] and shown == [placed] and report["fits"] == [1]
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    from src import foreground
    prepared = foreground.render_frames(tmp_path, shown, record)
    assert prepared[0] != placed and scene_planner.picture_id(prepared[0]) == scene_planner.picture_id(source)
    assert lineage.source_chain(prepared[0])
    assert prepared == foreground.render_frames(tmp_path, shown, pc.load(tmp_path))
    with Image.open(prepared[0]) as out:
        assert out.getchannel("R").getextrema() == (0, 0)
        assert out.width >= 600 and out.width * 16 == out.height * 9
    saved = record["beats"][0]["foreground"]
    assert saved["intruder"] == look["intruder"]
    x, y, r, b = saved["pixels"]
    ky, kx, kb, kr = look["needed_box"]
    assert x < kx * 1.08 and r > kr * 1.08 and y < ky * 1.92 and b > kb * 1.92
    assert len(calls) == 1
    proof = picture_checks.proof(record)
    receipt = {"picture_sentences": proof}
    assert picture_checks.release(tmp_path, {"beat_coverage": receipt}, receipt)["status"] == "pass"
    saved["pixels"] = [0, 0, 1080, 1920]
    assert pc.sentence_problems(record) == [1]
    with pytest.raises(ValueError):
        foreground.render_frames(tmp_path, shown, record)
    (tmp_path / pc.COVERAGE_FILE).write_text(json.dumps(record), encoding="utf-8")
    assert picture_checks.release(tmp_path, {"beat_coverage": receipt}, receipt)["status"] == "fail"


@pytest.mark.parametrize("look", [BLOCKED, {**PEOPLE, "intruder_box": []}, {**PEOPLE, "needed_box": []},
                                  {**PEOPLE, "needed_box": [0, 3, 23, True]},
                                  {**PEOPLE, "intruder_box": [-8, 3, 5, 610]}])
@pytest.mark.parametrize("opening", [False, True])
def test_impossible_or_unknown_crop_uses_a_checked_alternative(tmp_path, monkeypatch, look, opening):
    beats = script(tmp_path, *([] if opening else ["A first view of the walls."]), MINE)
    shot = photo(tmp_path, "bad", BLOCKED)
    spare = photo(tmp_path, "clean", None)
    first = [] if opening else [photo(tmp_path, "first", PEOPLE)]
    calls = provider(monkeypatch, {shot: look, spare: CLEAR, **{p: CLEAR for p in first}})
    shown, report = plan(tmp_path, beats, first + [shot], [spare])
    assert shown == first + [spare] and report["swapped"][-1]["beat"] == len(beats)
    assert len(calls) == len(beats) + 1
    assert not pc.sentence_problems(pc.write(tmp_path, beats, shown, report, SUBJECT))


@pytest.mark.parametrize("mode", ["storyboard", "no spare", "essential", "small"])
def test_no_credit_for_an_obstruction_that_cannot_be_removed(tmp_path, monkeypatch, mode):
    beats = script(tmp_path, MINE)
    look = PEOPLE if mode in ("essential", "small") else BLOCKED
    placed = photo(tmp_path, "shot", look, size=(630, 1120) if mode == "small" else (1080, 1920))
    if mode == "essential":
        image_presentation.designate(placed, "Required in full")
    spare = [photo(tmp_path, "spare", None)] if mode == "storyboard" else []
    calls = provider(monkeypatch, {placed: look})
    shown, report = plan(tmp_path, beats, [placed], spare, storyboard=mode == "storyboard")
    gate = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})
    assert not gate["ok"] and report["fits"] == [] and len(calls) == 1
    assert "foreground" in " ".join(gate["problems"])


@pytest.mark.parametrize("detail", [False, True])
def test_missing_verdict_or_stale_positive_cache_cannot_clear_the_frame(tmp_path, monkeypatch, detail):
    beats = script(tmp_path, MINE)
    shot = photo(tmp_path, "shot", PEOPLE)
    if detail:
        orig = photo(tmp_path, "original", PEOPLE)
        lineage.record_derived(shot, [orig], pc.DETAIL_OPERATION, {"box": [0, 0, 1, 1]})
    calls = provider(monkeypatch, {shot: {}})
    shown, report = plan(tmp_path, beats, [shot])
    assert not report["fits"] and not bi.load_fit_cache()
    calls = provider(monkeypatch, {shot: PEOPLE})
    shown, report = plan(tmp_path, beats, [shot])
    assert report["fits"] == [1] and len(calls) == 1
    cache = bi.load_fit_cache()
    key = report["match_keys"][0]
    cache[key]["foreground"]["pixels"] = [0, 0, 1080, 1920]
    bi.save_fit_cache(cache)
    assert pc.sentence_problems(pc.assessed(tmp_path, beats, shown, report, SUBJECT)) == [1]
    del cache[key]["foreground"]
    bi.save_fit_cache(cache)
    assert pc.sentence_problems(pc.assessed(tmp_path, beats, shown, report, SUBJECT)) == [1]
