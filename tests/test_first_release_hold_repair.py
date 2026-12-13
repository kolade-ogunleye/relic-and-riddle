"""First release: a Reel still that its own words keep on screen past the hold limit is cut in two before the
photo coverage gate judges (a dev run on 2026-12-13 ended with nothing rendered: "a photograph on screen over 6 s:
beat 11 6.1 s", its last beat, 6.08 s, no pause for fit_holds to move a cut into). The second part takes a picture
the gate accepts and the picture check judges right for its words; with none, the plan and the refusal stay as
they were. The limit, the gate and the narration are unchanged."""

import copy
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, scene_planner
from src import picture_coverage as pc

STEP, SAID = 0.4, 0.32    # a word every 0.4 s, 0.32 s long: 0.08 s between words, no pause to move a cut into
LIMIT = 6.0


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(config, "REEL_PHOTO_HOLD_MAX", LIMIT)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def photos(folder: Path, count: int, size: tuple[int, int] = (270, 480), approved: bool = True) -> list[Path]:
    """`count` different photos; `approved`: each with a Topic-tier credit record (a detail crop's source)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths, images = [], []
    for index in range(count):
        name = f"{index + 1:02d}_commons.jpg"
        pixels = np.random.default_rng(index).integers(0, 256, (size[1], size[0], 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        paths.append(folder / name)
        images.append({"file": name, "title": f"File:{name}", "license": "CC0",
                       "source_url": f"https://example.org/{name}",
                       "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "the site"}})
    if approved:
        (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return paths


def narration(counts: list[int], tail: float = 0.08, pauses: dict[tuple[int, int], float] | None = None):
    """(words, beats, durations) for beats of `counts` words, as segment_beats shapes them: a beat runs until the
    next one starts, the last until the voice ends (`tail` after its last word). `pauses`: silence added before
    word j of beat i."""
    words, beats, at = [], [], 0.0
    for i, count in enumerate(counts):
        first = len(words)
        for j in range(count):
            at += (pauses or {}).get((i, j), 0.0)
            words.append({"word": f"w{i}x{j}", "start": round(at, 6), "dur": SAID})
            at += STEP
        beats.append({"start": words[first]["start"], "text": " ".join(w["word"] for w in words[first:]),
                      "word_span": [first, len(words)]})
    total = words[-1]["start"] + SAID + tail
    for beat, nxt in zip(beats, beats[1:] + [None], strict=True):
        beat["end"] = nxt["start"] if nxt else total
    return words, beats, [b["end"] - b["start"] for b in beats]


def plan_gate(beats, scenes, durations, words):
    """The plan as the render loop judges it: cuts moved into pauses first (fit_holds), then the gate."""
    beats, durations, moves = scene_planner.fit_holds(beats, scenes, durations, words)
    return beats, durations, moves, scene_planner.reel_photo_coverage(scenes, durations)


def every_word_on_one_shot(words, beats):
    for word in words:
        on = [b for b in beats if b["start"] - 1e-9 <= word["start"] < b["end"] - 1e-9]
        assert len(on) == 1 and word["word"] in on[0]["text"].split()
    assert " ".join(b["text"] for b in beats).split() == [w["word"] for w in words]


def last_beat_plan(tmp_path, spare: int = 2):
    """Nine shots, a graphic then seven photos (4.4 s each) and a last photo of 15 words: 6.08 s to the voice's
    end. `spare` more photos stay unused in the pool."""
    pool = photos(tmp_path / "topic", 8 + spare)
    words, beats, durations = narration([11] * 8 + [15], tail=0.16)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:8]]
    return pool, words, beats, scenes, durations


# ------------------------------------------------------------------ (a) the last beat, an unused photo that fits
def test_the_last_beats_long_still_is_cut_in_two_with_an_unused_photo_that_shows_its_words(tmp_path):
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    beats, durations, moves, before = plan_gate(beats, scenes, durations, words)
    assert moves == [] and durations[-1] == pytest.approx(6.08)
    assert before["problems"] == ["a photograph on screen over 6 s: beat 9 6.1 s"]    # the run's refusal
    asked = []

    def check(picture, line):
        asked.append((Path(picture).name, line))
        return True
    got_beats, got_scenes, got_durations, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, check)
    after = scene_planner.reel_photo_coverage(got_scenes, got_durations)
    assert after["ok"] and after["long_holds"] == [] and after["repeats"] == []
    assert after["photo_beats"] == before["photo_beats"] + 1 == after["distinct"]
    assert len(got_beats) == len(got_scenes) == len(got_durations) == 10
    assert got_scenes[:9] == scenes and got_scenes[9] == pool[8]          # the first unused photo, on the second part
    assert sum(got_durations) == pytest.approx(sum(durations), abs=1e-6)  # no audio is cut or stretched
    assert got_durations[:8] == durations[:8]
    assert all(scene_planner.MIN_BEAT <= d <= LIMIT for d in got_durations[8:])
    every_word_on_one_shot(words, got_beats)
    assert [round(b["end"] - b["start"], 6) for b in got_beats] == [round(d, 6) for d in got_durations]
    # the cut is on a word's start (no pause in this beat), the nearest to the shot's middle
    start = beats[8]["start"]
    assert got_beats[9]["start"] == got_beats[8]["end"] == pytest.approx(start + 8 * STEP)
    assert got_beats[8]["word_span"] + got_beats[9]["word_span"] == [88, 96, 96, 103]
    assert asked == [(pool[8].name, got_beats[9]["text"])]                # judged against the words said over it
    assert origin == [0, 1, 2, 3, 4, 5, 6, 7, 8, 8]
    assert repairs == [{"beat": 9, "added_beat": 10, "seconds": 6.08, "cut": round(start + 8 * STEP, 3),
                        "picture": pool[8].name, "tier": "exact", "line": got_beats[9]["text"],
                        "from": pool[7].name}]
    assert beats[8]["end"] - beats[8]["start"] == pytest.approx(6.08)     # the caller's plan is not written to


def test_a_photo_the_check_refuses_is_passed_over_for_one_it_accepts(tmp_path):
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    _, got_scenes, got_durations, _, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: Path(picture) == pool[9])
    assert got_scenes[9] == pool[9] and repairs[0]["picture"] == pool[9].name
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]


# ------------------------------------------------------------------ (b) no usable picture: the refusal as it was
@pytest.mark.parametrize("verdict", [False, None])
def test_with_no_picture_right_for_the_words_the_plan_and_the_refusal_stay(tmp_path, verdict):
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    snapshot = copy.deepcopy((beats, scenes, durations))
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: verdict)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == []
    assert (beats, scenes, durations) == snapshot
    assert scene_planner.reel_photo_coverage(got[1], got[2])["problems"] == [
        "a photograph on screen over 6 s: beat 9 6.1 s"]


def test_with_every_photo_in_use_and_no_crop_source_the_refusal_stays(tmp_path):
    pool = photos(tmp_path / "topic", 8, approved=False)     # no credit record: never a detail crop's source
    words, beats, durations = narration([11] * 8 + [15], tail=0.16)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool]
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: True,
                                         work_dir=tmp_path / "run")
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == []


def test_a_plan_the_gate_refuses_for_another_reason_too_is_left_alone(tmp_path):
    """All or nothing: with a repeat as well, the run would fail anyway, so nothing is asked and nothing changes
    (the refusal names both problems, as before)."""
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    scenes[3] = scenes[1]
    asked = []
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool,
                                         lambda picture, line: asked.append(picture) or True)
    assert got[1] is scenes and got[4] == [] and asked == []
    assert len(scene_planner.reel_photo_coverage(scenes, durations)["problems"]) == 2


# ------------------------------------------------------------------ (c) a long still in the middle of the video
def test_a_long_still_mid_video_is_cut_in_its_pause_clear_of_the_words(tmp_path):
    """Beat 4 says 14 words with half a second of silence inside it: 6.1 s, and no pause at either end for
    fit_holds. The cut goes into that silence, HOLD_CUT_MARGIN from the words on both sides."""
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 11, 11, 14, 11, 11], pauses={(3, 8): 0.5})
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:5]]
    beats, durations, moves, before = plan_gate(beats, scenes, durations, words)
    assert moves == [] and before["problems"] == ["a photograph on screen over 6 s: beat 4 6.1 s"]
    got_beats, got_scenes, got_durations, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]
    assert got_scenes == [*scenes[:4], pool[5], *scenes[4:]] and origin == [0, 1, 2, 3, 3, 4, 5]
    cut = got_beats[4]["start"]
    said_before, said_after = words[40]["start"] + SAID, words[41]["start"]   # beat 4's words 8 and 9
    assert said_after - said_before == pytest.approx(0.58)
    margin = scene_planner.HOLD_CUT_MARGIN
    assert said_before + margin - 1e-9 <= cut <= said_after - margin + 1e-9
    assert sum(got_durations) == pytest.approx(sum(durations), abs=1e-6)
    assert got_durations[:3] == durations[:3] and got_durations[5:] == durations[4:]
    assert all(scene_planner.MIN_BEAT <= d <= LIMIT for d in got_durations[3:5])
    every_word_on_one_shot(words, got_beats)
    assert repairs[0]["beat"] == 4 and repairs[0]["added_beat"] == 5 and repairs[0]["tier"] == "exact"


def test_a_still_too_long_for_two_shots_keeps_its_refusal(tmp_path):
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 11, 32, 11])          # 12.8 s: no cut leaves both parts within 6 s
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: True)
    assert got[0] is beats and got[1] is scenes and got[4] == []


def test_two_long_stills_are_both_cut_and_numbered_as_the_video_is(tmp_path):
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 16, 11, 16])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, got_durations, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]
    assert origin == [0, 1, 1, 2, 3, 3]
    assert [(r["beat"], r["added_beat"]) for r in repairs] == [(2, 3), (5, 6)]
    assert len({scene_planner.picture_id(p) for p in got_scenes}) == 6
    every_word_on_one_shot(words, got_beats)


# ------------------------------------------------------------------ (d) a plan within the limit
def test_a_plan_within_the_limit_comes_back_as_it_was(tmp_path):
    pool = photos(tmp_path / "topic", 10)
    words, beats, durations = narration([11] * 8 + [14], tail=0.08)     # the last shot: 5.68 s
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:8]]
    assert scene_planner.reel_photo_coverage(scenes, durations)["ok"]
    snapshot = copy.deepcopy((beats, scenes, durations))
    asked = []
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool,
                                         lambda picture, line: asked.append(picture) or True,
                                         work_dir=tmp_path / "run")
    assert got[0] is beats and got[1] is scenes and got[2] is durations
    assert (beats, scenes, durations) == snapshot and got[3] == list(range(9)) and got[4] == [] and asked == []
    assert not (tmp_path / "run").exists()                               # nothing made either


# ------------------------------------------------------------------ (e) only what the gate accepts
def test_a_copy_of_a_photo_on_screen_is_never_the_second_picture(tmp_path):
    """The pool's first unused file has the bytes of a photo already shown (the gate calls it a repeat): it is not
    even asked about; the next unused photo is taken."""
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path, spare=1)
    copy_of_second = tmp_path / "found" / "same_bytes.jpg"
    copy_of_second.parent.mkdir()
    copy_of_second.write_bytes(pool[1].read_bytes())
    asked = []
    _, got_scenes, got_durations, _, _ = scene_planner.split_long_holds(
        beats, scenes, durations, words, [copy_of_second, *pool], lambda picture, line: asked.append(picture) or True)
    assert asked == [pool[8]] and got_scenes[9] == pool[8]
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["repeats"] == []
    # and with nothing but the copy unused: no repair
    got = scene_planner.split_long_holds(beats, scenes, durations, words, [copy_of_second, *pool[:8]],
                                         lambda picture, line: True)
    assert got[1] is scenes and got[4] == []


def crop_plan(tmp_path, count: int, next_words: int):
    """The narration of a graphic, a 16-word still (6.4 s) and a last photo of `next_words` words; `count` photos,
    each approved and big enough for a punch-in."""
    pool = photos(tmp_path / "topic", count, size=(1400, 2000))
    words, beats, durations = narration([11, 16, next_words])
    return pool, words, beats, durations


def test_with_every_photo_in_use_a_detail_crop_the_gate_accepts_takes_the_second_part(tmp_path):
    """No unused photo: the cascade's detail crop. A crop of the split photograph itself would join it into the
    same hold, so the crop is of the next beat's photograph, whose joined hold stays within the limit."""
    pool, words, beats, durations = crop_plan(tmp_path, 2, next_words=6)       # the next photo: 2.48 s
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", pool[0], pool[1]]
    asked = []
    got_beats, got_scenes, got_durations, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: asked.append(picture) or True,
        work_dir=tmp_path / "run")
    after = scene_planner.reel_photo_coverage(got_scenes, got_durations)
    assert after["ok"] and after["detail_crops"] == 1 and after["photo_beats"] == 2 and asked == []
    assert pc.is_detail_crop(got_scenes[2]) and got_scenes[2].is_file()
    assert scene_planner.picture_id(got_scenes[2]) == scene_planner.picture_id(pool[1])
    assert got_durations[2] + got_durations[3] <= LIMIT                         # the crop and its photograph: one hold
    assert repairs[0]["tier"] == "detail_crop" and repairs[0]["picture"] == got_scenes[2].name
    every_word_on_one_shot(words, got_beats)


def test_a_crop_that_would_join_a_hold_past_the_limit_is_not_made(tmp_path):
    pool, words, beats, durations = crop_plan(tmp_path, 2, next_words=11)      # the next photo: 4.4 s
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", pool[0], pool[1]]
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: True,
                                         work_dir=tmp_path / "run")
    assert got[0] is beats and got[1] is scenes and got[4] == []
    assert scene_planner.reel_photo_coverage(got[1], got[2])["problems"] == [
        "a photograph on screen over 6 s: beat 2 6.4 s"]


def test_a_photograph_that_has_its_crop_gives_no_second_one(tmp_path):
    """DETAIL_CROPS_PER_PHOTO: the only photograph not beside the split already has a crop in the plan."""
    from src.lineage import record_derived
    pool = photos(tmp_path / "topic", 2, size=(1400, 2000))
    crop = tmp_path / "run" / "detail_crops" / "1" / pool[1].name
    crop.parent.mkdir(parents=True)
    with Image.open(pool[1]) as image:
        image.crop((0, 0, 700, 1244)).save(crop)
    record_derived(crop, [pool[1]], pc.DETAIL_OPERATION, {"box": [0, 0, 0.5, 0.62]})
    words, beats, durations = narration([6, 6, 11, 16])
    scenes = [pool[1], crop, tmp_path / "graphics" / "graphic_map.mp4", pool[0]]
    before = scene_planner.reel_photo_coverage(scenes, durations)
    assert before["problems"] == ["a photograph on screen over 6 s: beat 4 6.4 s"] and before["detail_crops"] == 1
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: True,
                                         work_dir=tmp_path / "run")
    assert got[1] is scenes and got[4] == []
    assert scene_planner.DETAIL_CROPS_PER_PHOTO == 1


def test_a_line_that_names_its_subject_takes_no_detail_crop(tmp_path):
    """As in the cascade: a named subject is never shown by a crop chosen for its detail."""
    pool, words, beats, durations = crop_plan(tmp_path, 2, next_words=6)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", pool[0], pool[1]]
    beats[1]["visual"] = pc.NAMED_SUBJECT
    got = scene_planner.split_long_holds(beats, scenes, durations, words, pool, lambda picture, line: True,
                                         work_dir=tmp_path / "run")
    assert got[1] is scenes and got[4] == []


# ------------------------------------------------------------------ (f) the records
def test_the_fit_report_and_the_other_records_follow_the_new_numbering(tmp_path):
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 16, 11, 11])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, _, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert origin == [0, 1, 1, 2, 3]
    report = {"fits": [2, 3], "judged": 3, "swapped": [{"beat": 3, "from": "x.jpg", "to": pool[1].name}],
              "unshown": [{"beat": 4, "line": beats[3]["text"], "picture": pool[2].name, "fallback": "kept",
                           "reason": "r"}],
              "tiers": [{"beat": 3, "tier": "exact", "to": pool[1].name, "cascade": False}], "macro_drifts": [3]}
    fit = scene_planner.split_fit_report(report, origin, repairs)
    assert fit["fits"] == [2, 3, 4]                                  # the kept part, the added shot, the next beat
    assert fit["swapped"][0]["beat"] == 4 and fit["tiers"][0]["beat"] == 4
    assert fit["unshown"][0]["beat"] == 5 and fit["macro_drifts"] == [4] and fit["judged"] == 3
    assert report["fits"] == [2, 3] and report["macro_drifts"] == [3]          # the caller's report is not written to
    rows = pc.coverage(got_beats, got_scenes, fit)
    assert [(r["beat"], r["picture"], r["tier"]) for r in rows[1:4]] == [
        (2, pool[0].name, pc.EXACT), (3, pool[3].name, pc.EXACT), (4, pool[1].name, pc.EXACT)]
    assert scene_planner.split_numbers(origin, [1, 2, 3, 4]) == [1, 2, 4, 5]
    assert scene_planner.split_numbers(origin, [{"beat": 3, "first": 2, "picture": "p"}], ("beat", "first")) == [
        {"beat": 4, "first": 2, "picture": "p"}]
    # the video check numbers the video's beats: both parts of the split are the plan's beat 2
    where = [0, 1, 2, 3]
    assert scene_planner.original_beats([2, 3, 4, 5], where, origin) == {2: [2], 3: [2], 4: [3], 5: [4]}
    assert scene_planner.renumber_feedback("Beat 3 shows a car; beats 4 and 5 repeat.", where, origin) == \
        "Beat 2 shows a car; beats 3 and 4 repeat."
    assert scene_planner.renumber_feedback("Beat 3: x", where) == "Beat 3: x"   # no split: as before
    assert scene_planner.original_beats([2, 4], [0, 1, 1, 2, 3, 3]) == {2: [2, 3], 4: [5, 6]}


def test_a_detail_crop_is_said_as_the_cascade_says_its_own(tmp_path):
    pool, words, beats, durations = crop_plan(tmp_path, 2, next_words=6)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", pool[0], pool[1]]
    got_beats, got_scenes, _, origin, repairs = scene_planner.split_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: False, work_dir=tmp_path / "run")
    fit = scene_planner.split_fit_report({"fits": [2, 3], "unshown": []}, origin, repairs)
    assert fit["fits"] == [2, 4]                                     # a crop is never "judged right"
    assert fit["tiers"] == [{"beat": 3, "tier": "detail_crop", "to": got_scenes[2].name, "cascade": True}]
    assert [(u["beat"], u["fallback"], u["filled_by"], u["line"]) for u in fit["unshown"]] == [
        (3, "detail_crop", got_scenes[2].name, got_beats[2]["text"])]
    row = pc.coverage(got_beats, got_scenes, fit)[2]
    assert row["tier"] == pc.DETAIL_CROP and row["cascade"] is True
    assert "a detail of one of the topic's photos is shown instead" in scene_planner.fit_note(fit)


# ------------------------------------------------------------------ the render stage's own step
@pytest.fixture
def coordinator(db, monkeypatch):
    import main
    monkeypatch.setattr(main.beat_images, "load_fit_cache", lambda: {})
    saved = []
    monkeypatch.setattr(main.beat_images, "save_fit_cache", lambda cache: saved.append(dict(cache)))
    coord = main.PipelineCoordinator(db)
    coord._held_looks = None
    return coord, saved


def looks(monkeypatch, fits):
    """The light model's look, the one outside call: `fits(name)` is its answer; returns the looks asked."""
    import main
    asked = []

    def line_fit(path, line, subject, cache, digest=None):
        asked.append((Path(path).name, line))
        cache[beat_images.fit_key(digest, line)] = {"fits": fits(Path(path).name)}
        return {"fits": fits(Path(path).name), "reason": "r", "cached": False}
    monkeypatch.setattr(main.beat_images, "line_fit", line_fit)
    return asked


def no_new_credit(shown):
    return [], "caption"


def test_the_render_stage_repairs_through_the_runs_picture_check_and_renumbers_the_fit_report(
        coordinator, monkeypatch, tmp_path):
    coord, saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: name == pool[9].name)
    fit = {"fits": [2, 9], "unshown": [], "stopped": ""}
    got_beats, got_scenes, got_durations, fit2, origin, repairs, credit = coord._split_long_holds(
        "r1", {"id": "t", "title": "T"}, tmp_path / "run", beats, scenes, durations, words, pool, fit, no_new_credit)
    assert credit is None                                             # no credit came with the picture
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"] and got_scenes[9] == pool[9]
    assert [name for name, _ in asked] == [pool[8].name, pool[9].name]       # one look each, in pool order
    assert {line for _, line in asked} == {got_beats[9]["text"]}
    assert coord._held_looks == coord.HELD_CHECK_CALLS - 2 and len(saved) == 1   # the run's budget; verdicts kept
    assert fit2["fits"] == [2, 9, 10] and fit["fits"] == [2, 9]
    assert origin[-2:] == [8, 8] and repairs[0]["picture"] == pool[9].name


def test_the_render_stage_keeps_the_plan_when_the_looks_are_spent_or_the_model_is_down(
        coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: True)
    coord._held_looks = 0
    fit = {"fits": [2], "stopped": ""}
    got = coord._split_long_holds("r1", {"id": "t"}, None, beats, scenes, durations, words, pool, fit, no_new_credit)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[3] is fit and got[5] == []
    coord._held_looks = None
    down = {"fits": [], "stopped": "the picture check could not run"}
    got = coord._split_long_holds("r1", {"id": "t"}, None, beats, scenes, durations, words, pool, down, no_new_credit)
    assert got[1] is scenes and got[3] is down and asked == []


def test_the_render_stage_takes_no_photo_whose_credit_the_caption_has_no_room_for(
        coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: True)

    def credited(shown):   # the first unused photo's credit takes the caption past Instagram's limit; the next fits
        if pool[8] in shown:
            return [{"file": str(pool[8])}], "x" * 2201
        return ([{"file": str(pool[9])}], "x" * 2200) if pool[9] in shown else ([], "caption")
    got = coord._split_long_holds("r1", {"id": "t"}, None, beats, scenes, durations, words, pool,
                                  {"fits": [], "stopped": ""}, credited)
    assert got[1][9] == pool[9] and [name for name, _ in asked] == [pool[9].name]
    assert got[6] == ([{"file": str(pool[9])}], "x" * 2200)          # the caption that credits the picture taken


def test_the_render_stage_takes_no_crop_whose_sources_credit_the_caption_has_no_room_for(coordinator, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, durations = crop_plan(tmp_path, 2, next_words=6)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", pool[0], pool[1]]
    fit = {"fits": [], "stopped": ""}
    args = ("r1", {"id": "t"}, tmp_path / "run", beats, scenes, durations, words, pool, fit)
    got = coord._split_long_holds(*args, no_new_credit)
    assert pc.is_detail_crop(got[1][2]) and got[6] is None             # the crop is taken when it brings no credit

    def credited(shown):
        return ([{"file": "source"}], "x" * 2201) if any(pc.is_detail_crop(p) for p in shown) else ([], "caption")
    got = coord._split_long_holds(*args, credited)
    assert got[0] is beats and got[1] is scenes and got[3] is fit and got[5] == [] and got[6] is None


def test_the_render_stage_keeps_the_plan_when_the_repair_itself_fails(coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)

    def broken(shown):
        raise OSError("credits unreadable")
    fit = {"fits": [], "stopped": ""}
    got = coord._split_long_holds("r1", {"id": "t"}, None, beats, scenes, durations, words, pool, fit, broken)
    assert got[0] is beats and got[1] is scenes and got[3] is fit and got[5] == [] and got[6] is None


def test_the_caption_credit_of_a_photo_fetched_for_one_line(monkeypatch, tmp_path):
    """_credit_caption: the beat images among the pictures shown, and the caption that credits them (what decides
    whether a second picture's credit still fits)."""
    import main
    topic_dir = tmp_path / "assets" / "t"
    pool = photos(topic_dir, 2)
    found = photos(tmp_path / "run" / "beat_images", 1, approved=False)[0]
    credit = {"file": str(found), "title": "File:Found.jpg", "artist": "A. Nother", "license": "CC BY 4.0",
              "source_url": "https://example.org/found"}
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path / "assets")
    on, text = main.PipelineCoordinator._credit_caption("t", "The caption.", [credit], None, [], [], pool)
    assert on == [] and text.startswith("The caption.")
    on2, text2 = main.PipelineCoordinator._credit_caption("t", "The caption.", [credit], None, [], [], [*pool, found])
    assert on2 == [credit] and text2.startswith("The caption.") and text2 != text and "A. Nother" in text2


def loop_stage(db, monkeypatch, tmp_path, pool):
    """The real render loop offline (tests/test_d16_graphic_repair._setup, the real gate): a hook photo, our map,
    a photo and a last photo of 15 words (6.08 s); the planner places the pool's first three photos. Returns
    (renders, payload, run): run() executes the stage."""
    import main
    from tests.test_d16_graphic_repair import _setup
    words, beats, _durations = narration([11, 11, 11, 15], tail=0.16)

    def plan_of(media, feedback):
        return [pool[0], next(m for m in media if m.name == "graphic_map.mp4"), pool[1], pool[2]]
    coord, renders, _start = _setup(db, monkeypatch, tmp_path, pool, plan_of, [], real_gate=True)
    monkeypatch.setattr(main, "segment_beats", lambda w, d: [dict(b) for b in beats])
    monkeypatch.setattr(main, "plan_scenes", lambda beats_, media, feedback="", **k: (
        plan_of([Path(m) for m in media], feedback), [b["end"] - b["start"] for b in beats_], "n"))
    payload = {"title": "T", "caption": "Story.", "narration": " ".join(w["word"] for w in words)}
    db.create_run("r_hold", "01_topic")

    def run():
        return coord._render_approve_publish({"id": "01_topic", "title": "The site"}, "r_hold", tmp_path / "run",
                                             payload, list(pool), pool[0], tmp_path / "v.mp3", tmp_path / "bed.wav",
                                             words, beats[-1]["end"], True, True, None)
    return renders, payload, run


def test_the_render_loop_renders_the_repaired_plan_and_records_the_repair(db, monkeypatch, tmp_path):
    pool = photos(tmp_path / "assets", 4, approved=False)          # one photo more than the plan places
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool)
    run()
    assert [[name for name, _sha in render] for render in renders] == [
        [pool[0].name, "graphic_map.mp4", pool[1].name, pool[2].name, pool[3].name]]
    gate = payload["photo_coverage_gate"]
    assert gate["ok"] and gate["long_holds"] == [] and gate["photo_beats"] == 4 and gate["cuts_moved"] == []
    assert [(r["beat"], r["added_beat"], r["seconds"], r["picture"], r["tier"], r["from"])
            for r in gate["holds_repaired"]] == [(4, 5, 6.08, pool[3].name, "exact", pool[2].name)]
    assert len(payload["beat_times"]) == 5
    coverage = json.loads((tmp_path / "run" / pc.COVERAGE_FILE).read_text(encoding="utf-8"))["beats"]
    assert [(row["beat"], row["picture"], row["tier"]) for row in coverage[3:]] == [
        (4, pool[2].name, pc.EXACT), (5, pool[3].name, pc.EXACT)]
    assert " ".join(row["line"] for row in coverage) == payload["narration"]   # every word on a shot


def test_the_render_loop_refuses_as_before_when_no_picture_is_left(db, monkeypatch, tmp_path):
    from src.visual_engine import MissingAssetsError
    pool = photos(tmp_path / "assets", 3, approved=False)          # every photo placed; none approved for a crop
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool)
    with pytest.raises(MissingAssetsError) as refusal:
        run()
    assert str(refusal.value) == ("Reel photo coverage: a photograph on screen over 6 s: beat 4 6.1 s. "
                                  "Add distinct photos or revise the storyboard before rendering.")
    assert renders == [] and payload["photo_coverage_gate"]["holds_repaired"] == []
    assert payload["photo_coverage_gate"]["long_holds"] == [{"beats": [4], "seconds": 6.08}]


def test_the_render_loop_runs_the_repair_between_the_cut_moves_and_the_gates_verdict():
    """The order the loop keeps (fit_holds, the gate, the split only for a long hold, the gate again, the record),
    read from main.py: the loop itself needs a whole run to execute."""
    source = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    marks = ["beats, durations, hold_moves = fit_holds(beats, scenes, durations, words)",
             "coverage_gate = reel_photo_coverage(scenes, durations)",
             'if coverage_gate.get("long_holds") and plan_notes != STORYBOARD_NOTES:',   # an approved storyboard stays
             "self._split_long_holds(",
             "used, caption = credit",
             "coverage_gate, planned = reel_photo_coverage(scenes, durations), list(scenes)",
             '"holds_repaired": holds_repaired}',
             'if not coverage_gate["ok"]:',
             'raise MissingAssetsError("Reel photo coverage: " + "; ".join(coverage_gate["problems"])']
    at = [source.index(mark) for mark in marks]
    assert at == sorted(at) and all(source.count(mark) == 1 for mark in marks)
    assert "REEL_PHOTO_HOLD_MAX = 6.0\n" in (Path(__file__).resolve().parent.parent / "src" / "config.py").read_text(
        encoding="utf-8")
