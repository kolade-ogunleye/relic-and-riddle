"""Only the measured camera window can stand in for an obstructed shot."""
import pytest
from PIL import Image

from src import foreground, motion, parallax, photo_focus, picture_checks, scene_planner, still_camera, video_composer
from src import picture_coverage as pc
from tests.test_rc104_foreground import CLEAR, PEOPLE, photo, provider
from tests.test_rc104_foreground import only_fixtures as only_fixtures
from tests.test_rc104_full_look import MINE, SUBJECT, plan, script

OFF_CENTRE = {"intruder": "visitors", "intruder_box": [300, 840, 800, 1000], "needed_box": [400, 70, 600, 100]}


@pytest.fixture(autouse=True)
def isolated(only_fixtures, monkeypatch):
    monkeypatch.setattr(photo_focus, "of", lambda *a, **kw: None)
    monkeypatch.setattr(parallax, "chosen_box", lambda *a, **kw: None)


@pytest.mark.parametrize("position,macro", [(0, False), (1, True), (2, False), (3, False)])
def test_all_camera_moves_keep_the_named_edge_in_frame(tmp_path, monkeypatch, position, macro):
    beats = script(tmp_path, MINE)
    original = photo(tmp_path, "pillar", OFF_CENTRE)
    calls = provider(monkeypatch, {original: OFF_CENTRE})
    chosen, report = plan(tmp_path, beats, [original])
    assert picture_checks.check_plan(tmp_path, beats, chosen, report, SUBJECT, {"ok": True})["ok"]
    record = pc.write(tmp_path, beats, chosen, report, SUBJECT)
    shot, = foreground.render_frames(tmp_path, chosen, record)
    with Image.open(shot) as im:
        size = im.size

    def whole(window):
        relative = [v / size[j % 2] for j, v in enumerate(window)]
        x, y, r, b = photo_focus.in_original(shot, [relative])[0]
        assert x <= .07 < .1 <= r and y <= .4 < .6 <= b

    presets = parallax.MACRO if macro else parallax.preset_for(position, 4)
    if position == 0:
        presets = parallax.HOOK_PRESET
    _, view = parallax.framed(shot, MINE, SUBJECT, presets, 0, lambda: None)
    assert view and view["start"] != view["end"] and not view["ground"]
    for end in ("start", "end"):
        whole(view[end])
    camera_kind = video_composer._camera_kind(shot, position, 4, {position} if macro else set(), 1080, 1920)
    move = still_camera.motion_for(camera_kind, 150)
    camera = still_camera.Camera(size, (1080, 1920), camera_kind, motion=move)
    for i in range(150):
        whole(camera.window(i))
    assert camera.window(0) != camera.window(149)
    assert not motion.animatable(shot)
    assert len(calls) == 1


@pytest.mark.parametrize("cleared_detail", [True, False])
def test_a_changed_view_of_a_picture_is_compared_with_its_detail(tmp_path, monkeypatch, cleared_detail):
    beats = script(tmp_path, "The left statue stands at the temple.", "Two years passed.",
                   "Stripes stand on the left statue.")
    original = photo(tmp_path, "pillars", None, size=(3500, 2048))
    other = photo(tmp_path, "graphic_timeline", None)
    # The old central shot is nowhere near the detail. The clear view uses its left edge.
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (0, .12, .27, .83), tmp_path, {})
    look = {"intruder": "visitors", "intruder_box": [250, 250, 790, 730], "needed_box": [350, 65, 590, 130]}
    shots = [original, other, detail]
    calls = provider(monkeypatch, {original: look, detail: PEOPLE if cleared_detail else CLEAR})
    shown, report = plan(tmp_path, beats, shots, storyboard=True)
    assert shown == shots and len(calls) == 2
    before = scene_planner.crop_repeats(beats, shown, SUBJECT, tmp_path)
    assert not before
    gate = scene_planner.reel_photo_coverage(shown, [2, 2, 2], before)
    assert gate["ok"]
    final = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, gate)
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    prepared = foreground.render_frames(tmp_path, shown, record)
    assert pc.is_detail_crop(prepared[2])
    assert not final["ok"] and final["crop_repeats"][0]["beat"] == 3
    assert final["crop_repeats"][0]["overlap"] > pc.DETAIL_MAX_IOU
    saved = {"picture_sentences": picture_checks.proof(record)}
    assert picture_checks.release(tmp_path, {"beat_coverage": saved}, saved)["status"] == "fail"
    assert len(calls) == 2


@pytest.mark.parametrize("missing", ["photo", "detail", None])
def test_a_distinct_reframed_shot_needs_both_measured_windows(tmp_path, monkeypatch, missing):
    from src import config

    beats = script(tmp_path, "The statue stands at the temple.", "Two years passed.", "The right pillar cracked.")
    original = photo(tmp_path, "pillars", OFF_CENTRE, size=(3500, 2048))
    other = photo(tmp_path, "graphic_timeline", None)
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (.6, .12, .815, .78), tmp_path, {})
    calls = provider(monkeypatch, {original: OFF_CENTRE, detail: CLEAR})
    shots = [original, other, detail]
    shown, report = plan(tmp_path, beats, shots, storyboard=True)
    assert shown == shots and len(calls) == 2
    measure = parallax.shown_windows

    def windows(view, *args, **kw):
        if missing == ("detail" if pc.is_detail_crop(view) else "photo"):
            return []
        return measure(view, *args, **kw)

    monkeypatch.setattr(parallax, "shown_windows", windows)
    gate = scene_planner.reel_photo_coverage(shown, [2, 2, 2], [])
    assert gate["ok"]
    final = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, gate)
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    saved = {"picture_sentences": picture_checks.proof(record)}
    outcome = picture_checks.release(tmp_path, {"beat_coverage": saved}, saved)
    if missing:
        assert not final["ok"] and "could not be compared" in final["problems"][-1]
        assert "checked_views" not in report and outcome["status"] == "fail"
    else:
        assert final["ok"] and record["checked_views"] and outcome["status"] == "pass"
        # The preview and the full export use identical source pixels.
        monkeypatch.setattr(config, "VIDEO_WIDTH", 720)
        monkeypatch.setattr(config, "VIDEO_HEIGHT", 1280)
        assert foreground.prepared(foreground.render_frames(tmp_path, shown, record)[0])
        record["beats"][0]["sentence"] += " Changed."
        assert pc.sentence_problems(record) == [3]
    assert len(calls) == 2


def test_flat_camera_fallback_cannot_repeat_a_detail(tmp_path, monkeypatch):
    from PIL import ImageDraw

    original = tmp_path / "left_figure.png"
    art = Image.new("RGB", (3500, 2048), "#575757")
    draw = ImageDraw.Draw(art)
    for x in range(0, 635, 16):
        draw.rectangle((x, 310, x + 7, 1428), fill="#cecece")
    art.paste("red", (1402, 520, 2520, 1600))
    art.save(original)
    other = photo(tmp_path, "graphic_timeline", None)
    beats = script(tmp_path, "The left statue rises at the temple.", "The temple was abandoned.",
                   "Stripes stand on the left statue.")
    first = parallax.shown_windows(original, beats[0]["text"], SUBJECT, tmp_path / "first.jpg")
    detail, _ = pc.detail_crop(original, tmp_path, [], 9 / 16, 600, beats[2]["text"], taken=first, title=SUBJECT)
    look = {"intruder": "visitors", "intruder_box": [250, 400, 790, 730], "needed_box": [350, 132, 590, 222]}
    calls = provider(monkeypatch, {original: look, detail: CLEAR})
    shots = [original, other, detail]
    shown, report = plan(tmp_path, beats, shots, storyboard=True)
    assert shown == shots and len(calls) == 2
    final = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    views = foreground.render_frames(tmp_path, shown, record)
    a, b = (photo_focus.in_original(views[i], parallax.shown_windows(
        views[i], beats[i]["text"], SUBJECT, tmp_path / f"{i}.jpg")) for i in (0, 2))
    assert max(pc.iou(x, y) for x in a for y in b) < pc.DETAIL_MAX_IOU

    def flat(i):
        with Image.open(views[i]) as image:
            size = image.size
        kind = video_composer._camera_kind(views[i], i, len(views), set(), 1080, 1920)
        camera = still_camera.Camera(size, (1080, 1920), kind, still_camera.motion_for(kind, 90),
                                     video_composer.VideoComposer.compute_focal_point(views[i]))
        return photo_focus.in_original(views[i], [
            [n / size[j % 2] for j, n in enumerate(camera.window(k))] for k in range(90)])

    left, close = flat(0), flat(2)
    peak = max(pc.iou(x, y) for x in left for y in close)
    assert peak > .29
    assert not final["ok"] and final["crop_repeats"][0]["overlap"] >= round(peak, 2)
    saved = {"picture_sentences": picture_checks.proof(record)}
    assert picture_checks.release(tmp_path, {"beat_coverage": saved}, saved)["status"] == "fail"
    assert len(calls) == 2


@pytest.mark.parametrize("box", [None, [], [0, 0, 1], [0, 0, 0, 0], [0, 0, "bad", 1], [0, 0, 2, 1],
                                 [0, 0, True, 1], [.6, .12, .815, .78]])
def test_broken_geometry_cannot_turn_a_repeat_into_a_clearance(tmp_path, monkeypatch, box):
    import json

    from src import lineage

    beats = script(tmp_path, "The left statue stands at the temple.", "Two years passed.",
                   "Stripes stand on the left statue.")
    original = photo(tmp_path, "pillars", OFF_CENTRE, size=(3500, 2048))
    other = photo(tmp_path, "graphic_timeline", None)
    with Image.open(original) as source:
        art = source.convert("RGB")
    art.paste("blue", (100, 320, 550, 1410))
    art.save(original)
    detail = pc._save_crop(original, art, (0, .12, .215, .78), tmp_path, {})
    look = {"intruder": "visitors", "intruder_box": [250, 250, 790, 730], "needed_box": [350, 65, 590, 130]}
    calls = provider(monkeypatch, {original: look, detail: CLEAR})
    shown, report = plan(tmp_path, beats, [original, other, detail], storyboard=True)
    assert shown == [original, other, detail] and len(calls) == 2
    proof = lineage.sidecar(detail)
    valid = proof.read_bytes()
    data = json.loads(valid)
    data["settings"] = {"box": box} if box is not None else {}
    proof.write_text(json.dumps(data), encoding="utf-8")
    final = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})
    proof.write_bytes(valid)
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    saved = {"picture_sentences": picture_checks.proof(record)}
    assert not final["ok"] and "checked_views" not in report
    assert picture_checks.release(tmp_path, {"beat_coverage": saved}, saved)["status"] == "fail"
    assert len(calls) == 2


def test_a_valid_view_receipt_is_bound_to_the_exact_mapping(tmp_path, monkeypatch):
    import json

    from src import lineage

    beats = script(tmp_path, "The statue stands at the temple.", "Two years passed.", "The right pillar cracked.")
    original = photo(tmp_path, "pillars", OFF_CENTRE, size=(3500, 2048))
    other = photo(tmp_path, "graphic_timeline", None)
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (.60, .12, .815, .78), tmp_path, {})
    provider(monkeypatch, {original: OFF_CENTRE, detail: CLEAR})
    shown, report = plan(tmp_path, beats, [original, other, detail], storyboard=True)
    assert picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})["ok"]
    first = pc.write(tmp_path, beats, shown, report, SUBJECT)
    assert not pc.sentence_problems(first)
    proof = lineage.sidecar(detail)
    data = json.loads(proof.read_bytes())
    data["settings"]["box"] = [0, .12, .215, .78]
    proof.write_text(json.dumps(data), encoding="utf-8")
    second = pc.write(tmp_path, beats, shown, report, SUBJECT)
    saved = {"picture_sentences": picture_checks.proof(second)}
    assert pc.sentence_problems(second) == [3]
    assert picture_checks.release(tmp_path, {"beat_coverage": saved}, saved)["status"] == "fail"
    with pytest.raises(ValueError):
        foreground.render_frames(tmp_path, shown, first)


@pytest.mark.parametrize("damage", ["missing", "empty", "missing operation", "other operation", "no parent"])
@pytest.mark.parametrize("changed", [False, True])
def test_the_generated_detail_still_needs_its_mapping_if_the_record_is_lost(tmp_path, monkeypatch, damage, changed):
    import json

    from src import lineage

    beats = script(tmp_path, "The statue stands at the temple.", "Two years passed.", "The right pillar cracked.")
    original = photo(tmp_path, "pillars", OFF_CENTRE, size=(3500, 2048))
    other = photo(tmp_path, "graphic_timeline", None)
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (.6, .12, .815, .78), tmp_path, {})
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": True, "images": [{
        "file": original.name, "title": "West temple with cracked stone pillars", "artist": "A. Person",
        "license": "CC0", "source_url": "https://example.org/temple"}]}), encoding="utf-8")
    calls = provider(monkeypatch, {original: OFF_CENTRE if changed else CLEAR, detail: CLEAR})
    shown, report = plan(tmp_path, beats, [original, other, detail], storyboard=True)
    assert shown == [original, other, detail] and len(calls) == 2
    proof = lineage.sidecar(detail)
    valid = proof.read_bytes()
    data = json.loads(valid)
    if damage == "missing":
        proof.unlink()
    elif damage == "empty":
        proof.write_text("", encoding="utf-8")
    else:
        if damage == "missing operation":
            del data["operation"]
        if damage == "other operation":
            data["operation"] = "colour_balance"
        if damage == "no parent":
            data["sources"] = []
        proof.write_text(json.dumps(data), encoding="utf-8")
    gate = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    receipt = {"picture_sentences": picture_checks.proof(record)}
    assert not gate["ok"] and "checked_views" not in report
    assert record["beats"][2]["image"] == "detail"
    assert pc.sentence_problems(record) == [3]
    assert picture_checks.release(tmp_path, {"beat_coverage": receipt}, receipt)["status"] == "fail"
    with pytest.raises(ValueError):
        foreground.render_frames(tmp_path, shown, record)
    assert len(calls) == 2 and pc._crop_looks(tmp_path) == 1
    proof.write_bytes(valid)
    assert picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})["ok"]
    assert len(calls) == 2 and pc._crop_looks(tmp_path) == 1


def test_a_generated_detail_needs_its_mapping_before_the_first_look(tmp_path, monkeypatch):
    import json

    from src import lineage

    original = photo(tmp_path, "pillars", None, size=(3500, 2048))
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (.6, .12, .815, .78), tmp_path, {})
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": True, "images": [{
        "file": original.name, "title": "West temple with cracked stone pillars", "artist": "A. Person",
        "license": "CC0", "source_url": "https://example.org/temple"}]}), encoding="utf-8")
    calls = provider(monkeypatch, {detail: CLEAR})
    proof = lineage.sidecar(detail)
    valid = proof.read_bytes()
    proof.unlink()
    cache = {}
    refused = pc.crop_look(detail, SUBJECT, cache, tmp_path, line="The right pillar cracked.")
    assert not calls and not cache and pc._crop_looks(tmp_path) == 0
    assert refused and refused["failed"]
    proof.write_bytes(valid)
    assert pc.crop_look(detail, SUBJECT, cache, tmp_path, line="The right pillar cracked.")["fits"]
    assert len(calls) == pc._crop_looks(tmp_path) == 1


@pytest.mark.parametrize("damage", ["after check", "before check", "removed projection"])
def test_copies_with_a_record_need_a_trustworthy_mapping_even_on_a_cache_hit(tmp_path, monkeypatch, damage):
    import json

    from src import lineage

    beats = script(tmp_path, "The right pillar cracked.")
    original = photo(tmp_path, "pillars", OFF_CENTRE, size=(3500, 2048))
    with Image.open(original) as source:
        detail = pc._save_crop(original, source, (.6, .12, .815, .78), tmp_path, {})
    copy = tmp_path / "reused.png"
    copy.write_bytes(detail.read_bytes())
    settings = json.loads(lineage.sidecar(detail).read_bytes())["settings"]
    lineage.record_derived(copy, [original], pc.DETAIL_OPERATION, settings)
    assert pc.is_detail_crop(copy) and not pc.generated_detail(copy)
    calls = provider(monkeypatch, {detail: CLEAR, copy: CLEAR})
    _, report = plan(tmp_path, beats, [detail], storyboard=True)
    assert picture_checks.check_plan(tmp_path, beats, [copy], report, SUBJECT, {"ok": True})["ok"]
    clean = pc.write(tmp_path, beats, [copy], report, SUBJECT)
    assert not pc.sentence_problems(clean) and foreground.render_frames(tmp_path, [copy], clean) == [copy]
    assert len(calls) == pc._crop_looks(tmp_path) == 1
    if damage == "removed projection":
        clean["beats"][0].pop("projection", None)
        assert pc.sentence_problems(clean) == [1]
        with pytest.raises(ValueError):
            foreground.render_frames(tmp_path, [copy], clean)
        return
    # Move onto the red figure. A second all-green region can reproduce the same pixels exactly.
    lineage.record_derived(copy, [original], pc.DETAIL_OPERATION, {**settings, "box": [.785, .12, 1, .78]})
    assert not foreground.projection(copy, True)
    if damage == "after check":
        with pytest.raises(ValueError):
            foreground.render_frames(tmp_path, [copy], clean)
    assert not picture_checks.check_plan(tmp_path, beats, [copy], report, SUBJECT, {"ok": True})["ok"]
    changed = pc.write(tmp_path, beats, [copy], report, SUBJECT)
    proof = {"picture_sentences": picture_checks.proof(changed)}
    assert picture_checks.release(tmp_path, {"beat_coverage": proof}, proof)["status"] == "fail"
    assert len(calls) == pc._crop_looks(tmp_path) == 1
