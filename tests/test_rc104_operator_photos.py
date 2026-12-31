"""An explicit picture request survives planning, with final frame review still compulsory."""

import copy

import pytest
from test_rc104_full_look import SUBJECT, isolated as isolate_fixture, plan, script
from test_rc104_photo_directions import LINE, NOTE, OTHER, pool as pool_fixture
from test_rc104_picture_match import _answers

from src import beat_images, config, foreground, lineage, motion, photo_directions, picture_checks
from src import operator_photos as op
from src import picture_coverage as pc
from src import picture_set, scene_planner, video_qa
from src.credits import load_credits, save_credits
from src.visual_engine import MissingAssetsError

isolated = isolate_fixture
pool = pool_fixture


def test_no_picture_check_can_pass_after_missing_one_of_the_beats(tmp_path, monkeypatch):
    beats = script(tmp_path, OTHER, LINE)
    monkeypatch.setattr(video_qa.free_llm, "enabled", lambda: True)
    monkeypatch.setattr(video_qa.free_llm, "available", lambda: True)
    monkeypatch.setattr(video_qa, "extract_frames", lambda *a: [tmp_path / "one.jpg"])
    monkeypatch.setattr(video_qa, "image_block", lambda *a: {"type": "image"})
    monkeypatch.setattr(video_qa, "beat_prompt", lambda *a: "Which subject?")
    monkeypatch.setattr(video_qa.free_llm, "call", lambda *a, **kw: pytest.fail("incomplete frames were sent"))
    assert video_qa.review_render(tmp_path / "master.mp4", beats, tmp_path / "cover.jpg", tmp_path) is None


def test_a_missing_line_explains_how_to_send_the_photo_for_that_sentence():
    gate = {"problems": ["A subject is missing."], "picture_lines": [{"match": "against", "line": LINE}]}
    assert '/photos upload' in scene_planner.coverage_refusal(gate)
    assert "complete sentence" in scene_planner.coverage_refusal(gate)


def test_a_pinned_opening_survives_a_motion_clip(tmp_path, monkeypatch):
    chosen = tmp_path / "chosen.png"
    chosen.write_bytes(b"photo")
    movie = tmp_path / "hook_test.mp4"
    movie.write_bytes(b"video")
    monkeypatch.setattr(scene_planner, "claude_available", lambda: False)
    monkeypatch.setattr(scene_planner.free_llm, "enabled", lambda: False)
    got, _, _ = scene_planner.plan_scenes(script(tmp_path, LINE), [movie, chosen], pinned={0: chosen})
    assert got == [chosen]


def _order(pool, method="note", line=LINE):
    photos = [p.path for p in picture_set.pictures(pool)]
    text = NOTE.replace(LINE, line)
    if method == "upload":
        credits = load_credits(pool)
        photo_directions.attach(credits, pool, photos[1], line)
        save_credits(pool, credits)
        return photos, {}
    return photos, {"text": text, photo_directions.FIELD: photo_directions.capture(pool.name, text)}


def _plan(folder, pool, beats, feedback, media):
    narration = " ".join(b["text"] for b in beats)
    choices = op.prepare(op.requests(pool.name, narration, feedback), media)
    pins = op.locked(op.place(choices, folder, beats))
    return choices, pins


@pytest.mark.parametrize("method", ["upload", "note"])
@pytest.mark.parametrize("opening", [True, False])
def test_the_requested_photo_skips_only_its_own_look_and_stays_through_release(
        tmp_path, pool, monkeypatch, method, opening):
    photos, feedback = _order(pool, method)
    # The last word of the previous sentence shares the shot with the pilot in the U-2 cut.
    beats = (script(tmp_path, LINE, OTHER) if opening else
             script(tmp_path, OTHER, LINE, cuts=[len(OTHER.split()) - 1]))
    chosen, pins = _plan(tmp_path, pool, beats, feedback, photos)
    k = int(not opening)
    assert pins == {k: photos[1]}
    calls = _answers(monkeypatch)
    blocked = {pc.line_key(beats[k]["text"]): {"tier": pc.SAME_KIND, "picture": photos[2]}}
    planned = [photos[0], photos[2]]
    scenes, report = plan(tmp_path, beats, planned, extras=[photos[1]], pinned=pins, kept=blocked)
    assert scenes[k] == photos[1] and not report["unshown"] and report["fits"] == [2 - k]
    assert report["judged"] == 1 and len(calls) == 1 and calls[0][0] == photos[2 * (1 - k)]
    assert "skipped" in op.note(report) and str(k + 1) in op.note(report)
    bound = op.certify(chosen, tmp_path, beats, scenes, report)
    gate = picture_checks.check_plan(tmp_path, beats, scenes, report, SUBJECT, {"ok": True})
    assert gate["ok"], gate
    record = pc.write(tmp_path, beats, scenes, report, SUBJECT)
    assert record["summary"] == {"exact": 1, "operator": 1}
    assert not pc.sentence_problems(record)
    row = record["beats"][k]
    assert row["tier"] == row["match"] == "operator" and not row["cascade"] and not row.get("foreground")
    assert row["sentence"] == (LINE if opening else f"{OTHER} {LINE}")
    assert not pc.cascade_beats(record)
    assert foreground.render_frames(tmp_path, scenes, record) == scenes
    op.check_media(bound, scenes)
    assert len(calls) == 1
    _release(tmp_path, record)


def _release(folder, record):
    master = folder / "master.mp4"
    master.write_bytes(b"composed")
    proof = {"picture_sentences": picture_checks.proof(record)}
    composition = {**proof, "master_sha256": lineage.sha256_file(master)}
    payload = {"beat_coverage": {**proof, "summary": record["summary"]}, "video_check": {"run": False, "issues": []}}

    def verdict():
        return picture_checks.release(folder, payload, composition)["status"]

    op.bind_review(master, payload)
    assert verdict() == "fail"
    payload["video_check"]["run"] = True
    assert verdict() == "fail"
    op.bind_review(master, payload)
    assert verdict() == "pass"
    payload["video_check"]["issues"].append({"beat": 1, "severity": "major"})
    assert verdict() == "fail"
    payload["video_check"]["issues"].clear()
    composition["master_sha256"] = "0" * 64
    assert verdict() == "fail"


@pytest.mark.parametrize("method", ["upload", "note"])
@pytest.mark.parametrize("operation", ["text_crop", "caption_strip_crop"])
@pytest.mark.parametrize("edge", ["top", "bottom", "left", "right"])
def test_a_caption_band_can_be_removed_from_an_explicit_choice(tmp_path, pool, monkeypatch, method, operation, edge):
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "copies")
    photos, feedback = _order(pool, method)
    boxes = {"top": [5, 210, 90, 870], "bottom": [900.0, 210, 990, 870],
             "left": [210, 5, 870, 90], "right": [210, 900, 870, 990]}
    cropped = beat_images.crop_text_band(photos[1], edge, boxes[edge], operation)
    assert cropped
    beats = script(tmp_path, LINE)
    chosen, pins = _plan(tmp_path, pool, beats, feedback, [cropped])
    assert pins == {0: cropped}
    scenes, report = plan(tmp_path, beats, [photos[0]], extras=[cropped], pinned=pins)
    bound = op.certify(chosen, tmp_path, beats, scenes, report)
    op.check_media(bound, scenes)
    assert scenes == [cropped] and not report["unshown"]
    assert picture_checks.check_plan(tmp_path, beats, scenes, report, SUBJECT, {"ok": True})["ok"]


@pytest.mark.parametrize("damage", ["name", "folder", "pixels", "rectangle", "repeated", "object", "angle", "bounds"])
def test_a_caption_band_cannot_be_used_to_hide_a_new_crop_or_changed_image(tmp_path, pool, monkeypatch, damage):
    import json

    from PIL import Image

    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "copies")
    photos, feedback = _order(pool)
    source = photos[1]
    cropped = beat_images.crop_text_band(source, "bottom", [890, 330, 940, 600])
    assert cropped
    orders = op.requests(pool.name, LINE, feedback)
    chosen = op.prepare(orders, [cropped])
    assert chosen[0].photo == cropped
    settings = json.loads(lineage.sidecar(cropped).read_text(encoding="utf-8"))["settings"]
    if damage in ("name", "folder"):
        other = tmp_path / cropped.name if damage == "folder" else cropped.with_name("other.png")
        other.write_bytes(cropped.read_bytes())
        cropped = other
    if damage == "pixels":
        with Image.open(cropped) as image:
            changed = image.copy()
        changed.putpixel((1, 1), (255, 1, 1))
        changed.save(cropped)
    if damage == "rectangle":
        settings["pixels"][3] -= 1
    if damage == "bounds":
        settings["text_box"] = [1100, 20, 1200, 30]
    if damage == "angle":
        settings["edge"] = "top"
    lineage.record_derived(cropped, [source], "edge_object_crop" if damage == "object" else "text_crop", settings)
    if damage == "repeated":
        cropped = beat_images.crop_text_band(cropped, "bottom", [900, 330, 940, 600])
        assert cropped
    with pytest.raises(MissingAssetsError):
        op.prepare(orders, [cropped])


def test_unchanged_single_photo_has_no_pre_render_or_final_cache_look(tmp_path, pool):
    photos, feedback = _order(pool)
    beats = script(tmp_path, LINE)
    chosen, pins = _plan(tmp_path, pool, beats, feedback, photos)
    scenes, report = plan(tmp_path, beats, [photos[0]], extras=photos[1:], pinned=pins)
    op.certify(chosen, tmp_path, beats, scenes, report)
    assert picture_checks.check_plan(tmp_path, beats, scenes, report, SUBJECT, {"ok": True})["ok"]
    assert scenes == [photos[1]]
    assert report["judged"] == report["cached"] == 0 and not report["fits"] and not report["unshown"]
    assert not beat_images.FIT_CACHE_FILE.exists()
    assert not pc.sentence_problems(pc.assessed(tmp_path, beats, scenes, report, SUBJECT))


@pytest.mark.parametrize("damage", ["wrong cut", "changed original", "changed prepared", "wrong parent", "mixed",
                                    "crop", "missing", "unexpected clip", "clip", "after", "other file"])
def test_preparation_and_render_have_to_use_the_same_original(tmp_path, pool, damage):
    photos, feedback = _order(pool)
    beats = script(tmp_path, LINE)
    original = photos[1]
    prepared = tmp_path / "balanced.png"
    prepared.write_bytes(photos[0].read_bytes())
    lineage.record_derived(prepared, [original], "colour_balance")
    orders = op.requests(pool.name, LINE, feedback)
    choices = op.prepare(orders, [prepared])
    assert choices[0].photo == prepared
    if damage in ("wrong parent", "mixed", "crop", "missing"):
        if damage == "wrong parent":
            lineage.record_derived(prepared, [photos[0]], "upscale")
        if damage == "mixed":
            lineage.record_derived(prepared, [original, photos[2]], "colour_balance")
        if damage == "crop":
            lineage.record_derived(prepared, [original], "detail_crop")
        with pytest.raises(MissingAssetsError):
            op.prepare(orders, [prepared] if damage != "missing" else [])
        return
    scenes, report = [prepared], {}
    if damage == "wrong cut":
        beats[0]["word_span"] = [0, 2]
    if damage == "changed original":
        original.write_bytes(b"replacement")
    if damage == "changed prepared":
        prepared.write_bytes(b"other")
    if damage == "other file":
        scenes[0] = original
    if damage in ("unexpected clip", "clip", "after"):
        bound = op.certify(choices, tmp_path, beats, scenes, report)
        movie = tmp_path / "composed.mp4"
        movie.write_bytes(b"motion")
        lineage.record_derived(movie, [photos[0] if damage == "unexpected clip" else prepared], "parallax")
        if damage == "clip":
            op.check_media(bound, [movie])
            return
        if damage == "after":
            movie.write_bytes(b"changed")
        with pytest.raises(MissingAssetsError):
            op.check_media(bound, [movie])
        return
    with pytest.raises(MissingAssetsError):
        op.certify(choices, tmp_path, beats, scenes, report)


def test_a_hold_never_merges_into_or_over_the_requested_shot(tmp_path, pool):
    photos, _ = _order(pool)
    beats = script(tmp_path, "Start now.", "They joined.", "He stayed.")
    shots = [photos[0], photos[1], photos[0]]
    kept = scene_planner.hold_for_short_pool(beats, shots, [1.0] * 3, available=2, locked={1},
                                             check=lambda *a: pytest.fail("asked to merge over a chosen photo"))
    assert kept[1] == shots and not kept[-1]["merged"]


def test_a_split_line_prefers_its_longest_shot_then_the_earliest_but_two_choices_need_two_shots(tmp_path, pool):
    photos, _ = _order(pool)
    beats = script(tmp_path, "Four men came back.", cuts=[2])
    choices = op.prepare({"Four men came back.": photos[1]}, photos)
    assert op.locked(op.place(choices, tmp_path, beats)) == {0: photos[1]}
    beats = script(tmp_path, "Four men came back.", cuts=[1])
    assert op.locked(op.place(choices, tmp_path, beats)) == {1: photos[1]}
    split = script(tmp_path, "Four men came back.", "We waited for them.", cuts=[1, 7])
    directed = op.prepare({"We waited for them.": photos[0], "Four men came back.": photos[1]}, photos)
    matches = op.locked(op.place(directed, tmp_path, split))
    assert matches == {0: photos[1], 1: photos[0]}
    script(tmp_path, OTHER, LINE)
    combined = [{"word_span": [0, len((OTHER + " " + LINE).split())], "text": OTHER + " " + LINE}]
    with pytest.raises(MissingAssetsError):
        op.place(op.prepare({OTHER: photos[0], LINE: photos[1]}, photos), tmp_path, combined)


def test_motion_never_replaces_a_selected_opening_even_with_a_cached_clip(tmp_path, pool, monkeypatch):
    photos, _ = _order(pool)
    monkeypatch.setattr(config, "MOTION_MAX_CLIPS", 2)
    monkeypatch.setattr(motion, "opening_slots", lambda *a: [True, True])
    monkeypatch.setattr(motion, "_clips_on_disk", lambda *a: pytest.fail("opened the archive"))
    out, used = motion.apply(None, photos[:2], tmp_path, allow_paid=False, keep_still={0})
    assert out == photos[:2] and not used


@pytest.mark.parametrize("damage", ["source", "request", "image", "picture", "sentence", "cascade", "tier",
                                    "foreground", "missing proof", "match_key"])
def test_the_operator_tier_cannot_clear_a_different_picture_or_line(tmp_path, pool, damage):
    photos, feedback = _order(pool)
    beats = script(tmp_path, LINE)
    choices, pins = _plan(tmp_path, pool, beats, feedback, photos)
    scenes, report = plan(tmp_path, beats, [photos[0]], extras=photos[1:], pinned=pins)
    op.certify(choices, tmp_path, beats, scenes, report)
    record = copy.deepcopy(pc.assessed(tmp_path, beats, scenes, report, SUBJECT))
    assert not pc.sentence_problems(record)
    row = record["beats"][0]
    if damage == "missing proof":
        del row["operator"]
    elif damage in row["operator"]:
        row["operator"][damage] = "f" * 64
    else:
        row[damage] = "wrong"
    assert pc.sentence_problems(record) == [1]


@pytest.mark.parametrize("method", ["note", "upload"])
@pytest.mark.parametrize("finding", [False, True])
def test_coordinator_keeps_the_photo_and_any_final_video_finding(
        db, monkeypatch, tmp_path, pool, curated_payload, method, finding):
    """Exercise real fit, hold, repair and proof in the coordinator with no external services."""
    from test_d16_graphic_repair import _flag, _setup
    from tests.stand_ins import fixed_beats

    folder = tmp_path / "episode"
    folder.mkdir()
    photos, feedback = _order(pool, method)
    lines = (OTHER, LINE, "The airplane brought the film back.")
    beats = script(folder, *lines)
    # The stand-in planner proposes a completely different photo for the pilot.
    wrong = [photos[0], photos[0], photos[2]]
    issue = "This photograph shows another person instead of the pilot."
    reports = [_flag(2, issue)] if finding else []
    coordinator, _, start = _setup(db, monkeypatch, tmp_path, photos, lambda *a: list(wrong),
                                   reports, lines=lines, drawn=())
    fixed_beats(monkeypatch, beats)
    monkeypatch.setattr(coordinator, "_feedback", lambda: feedback)
    calls = _answers(monkeypatch)
    masters = []

    def compose(scenes, voice, music, words, duration, master, **kwargs):
        masters.append(list(scenes))
        master.write_bytes(b"composed from approved photos")

    monkeypatch.setattr(coordinator.video_composer, "compose_video", compose)
    payload = dict(curated_payload, caption="The flight.", narration_script=" ".join(lines))
    db.create_run("photo_run", pool.name)
    start(payload, folder, "photo_run", topic={"id": pool.name, "title": "The photographs"})
    assert masters and all(cut[1] == photos[1] for cut in masters)
    assert calls and not any(path == photos[1] for path, *_ in calls)
    assert "Your photo choice on shot 2" in payload["scene_plan_note"]
    assert payload["beat_coverage"]["summary"]["operator"] == 1
    check = payload["video_check"]
    assert check["run"] and check["operator_photos"]
    assert bool(check["issues"]) == finding
    if finding:
        assert check["issues"][0]["issue"] == issue
        assert not check["issues"][0].get("warning")


@pytest.mark.parametrize("case", ["repeated", "weak", "two repairs"])
def test_recut_preserves_the_selected_shot_and_its_exact_words(tmp_path, monkeypatch, case, db):
    import json
    from main import PipelineCoordinator
    from tests.test_stab_standin import make_set

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    folder = tmp_path / "episode"
    folder.mkdir()
    lines = [f"The crew inspected the entire {color} chamber again."
             for color in "olive red green blue pink gold grey tan mauve brown white black".split()]
    beats = script(folder, *lines)
    words = json.loads((folder / "words.json").read_text(encoding="utf-8"))
    pool = make_set(tmp_path / "topic", [(f"Photo {i}.jpg", "Shows it.", "yes", True) for i in range(len(lines))])
    scenes = pool.copy()
    selected = 2 if case == "weak" else 3
    choice = op.prepare({lines[selected]: pool[selected]}, pool)
    pins = op.locked(op.place(choice, folder, beats))
    fit = {"tiers": [], "fits": [i + 1 for i in range(len(lines)) if i != selected], "unshown": [], "stopped": ""}
    op.initial(fit, scenes, pins, pool)
    if case == "weak":
        fit["tiers"].append({"beat": 4, "grade": pc.ALLOWED, "tier": pc.DETAIL_CROP, "to": scenes[3].name})
    else:
        scenes[1] = pool[selected]
        if case == "two repairs":
            scenes[7] = scenes[10]
    owner = PipelineCoordinator.__new__(PipelineCoordinator)
    owner.db = db
    asks = []
    monkeypatch.setattr(owner, "_line_check", lambda *a: (lambda p, s: asks.append((p, s)) or True, lambda: None))
    args = ("episode", {"title": SUBJECT, "id": "episode"}, beats, scenes, [2.] * len(lines),
            fit, {}, list(range(len(lines))), words)
    if case == "weak":
        new = owner._without_weak(*args)
    else:
        new = owner._fewer_shots(*args)
    cut, pictures, durations, report, _, where = new
    assert len(cut) == len(lines) - (2 if case == "two repairs" else 1)
    k = where[selected]
    assert pictures[k] == pool[selected] and cut[k] == beats[selected] and durations[k] == 2.
    assert where.count(k) == 1 and op.indices(report) == {k}
    assert all(p != pool[selected] for p, _ in asks)
    assert op.certify(choice, folder, cut, pictures, report) == {k: choice[0]}
    assert scene_planner.reel_photo_coverage(pictures, durations)["ok"]


def test_joining_other_shots_preserves_complete_timing_for_certification(tmp_path, pool):
    import json

    photos, feedback = _order(pool)
    beats = script(tmp_path, OTHER, LINE, "They travelled east.", "Then they turned.", "The plane landed.")
    words = json.loads((tmp_path / "words.json").read_text(encoding="utf-8"))
    scene_planner._worded(beats, words)
    choices, pins = _plan(tmp_path, pool, beats, feedback, photos)
    shots = [photos[0], photos[1], photos[2], photos[2], photos[0]]
    durations = [b["end"] - b["start"] for b in beats]
    fit = {"tiers": []}
    op.initial(fit, shots, pins, photos)
    cut, pictures, _, where, report = scene_planner.hold_for_short_pool(
        beats, shots, durations, available=3, locked=set(pins))
    assert report["merged"] and where[2] == where[3]
    merged = cut[where[2]]
    assert merged["word_span"] == [beats[2]["word_span"][0], beats[3]["word_span"][1]]
    assert merged["words"] == beats[2]["words"] + beats[3]["words"]
    assert merged["after"] == beats[3]["after"]
    assert op.certify(choices, tmp_path, cut, pictures, fit) == {1: choices[0]}


@pytest.mark.parametrize("method", ["note", "upload"])
def test_joining_the_rest_of_a_sentence_never_reassigns_the_selected_photo(tmp_path, pool, monkeypatch, method):
    line = ("When the survey team reached the quarry, they saw a massive stone block, "
            "still attached to the bedrock.")
    photos, feedback = _order(pool, method=method, line=line)
    beats = script(tmp_path, line, cuts=[7, 13])
    chosen, pins = _plan(tmp_path, pool, beats, feedback, photos)
    assert pins == {0: photos[1]}
    _answers(monkeypatch)
    shots, fit = plan(tmp_path, beats, [photos[0], photos[2], photos[0]], extras=[photos[1]], pinned=pins)
    joined = script(tmp_path, line, cuts=[7])
    assert op.locked(op.place(chosen, tmp_path, joined)) == {1: photos[1]}
    report = scene_planner.remap_beats(fit, [0, 1, 1], shots[:2])
    assert op.certify(chosen, tmp_path, joined, shots[:2], report) == {0: chosen[0]}


@pytest.mark.parametrize("damage", ["moved", "shortened", "missing tier"])
def test_the_original_request_has_to_survive_even_when_a_new_assignment_would_fit(
        tmp_path, pool, monkeypatch, damage):
    line = "When they came back, the chamber was gone."
    photos, feedback = _order(pool, line=line)
    beats = script(tmp_path, line, cuts=[5])
    choices, pins = _plan(tmp_path, pool, beats, feedback, photos)
    assert pins == {0: photos[1]}
    _answers(monkeypatch)
    shots, fit = plan(tmp_path, beats, [photos[0], photos[2]], extras=[photos[1]], pinned=pins)
    if damage == "missing tier":
        fit["tiers"] = []
    elif damage == "shortened":
        beats = script(tmp_path, line, cuts=[4])
    else:
        beats = script(tmp_path, line, cuts=[3])
        shots.reverse()
        fit["tiers"][0]["beat"] = 2
    with pytest.raises(MissingAssetsError):
        op.certify(choices, tmp_path, beats, shots, fit)
