"""First release: a Reel still that its own words keep on screen past the hold limit is repaired before the photo
coverage gate judges (a dev run on 2026-12-13 ended with nothing rendered: "a photograph on screen over 6 s:
beat 11 6.1 s", its last beat, 6.08 s, no pause for fit_holds to move a cut into). First one of its cuts moves
across whole words to the still beside it (round 2: no picture and no beat added; both changed lines judged right
under their pictures). Else it is cut in two and the second part takes a picture the gate accepts and the picture
check judges right for its words. With neither, the plan and the refusal stay as they were and the reason is
logged and recorded: only a picture judged right is ever placed or kept under new words (review round 1: no detail
crop, no unjudged picture). The limit, the gate and the narration are unchanged."""

import copy
import json
import logging
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, scene_planner
from src import picture_coverage as pc
from tests.stand_ins import fixed_beats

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


def split_only(beats, scenes, durations, words, pool, check, **more):
    """repair_long_holds where no picture already in the plan is judged right for a changed line (so no cut moves
    across words): the split's own cases. Returns its first five values, as the split alone gave them."""
    placed = set(scenes)
    return scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool,
        lambda picture, line: False if picture in placed else check(picture, line), **more)[:5]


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
    got_beats, got_scenes, got_durations, origin, repairs = split_only(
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
    assert repairs == [{"kind": "split", "beat": 9, "added_beat": 10, "seconds": 6.08,
                        "seconds_after": [3.2, 2.88], "cut": round(start + 8 * STEP, 3),
                        "picture": pool[8].name, "tier": "exact", "line": got_beats[9]["text"],
                        "from": pool[7].name}]
    assert beats[8]["end"] - beats[8]["start"] == pytest.approx(6.08)     # the caller's plan is not written to


def test_a_photo_the_check_refuses_is_passed_over_for_one_it_accepts(tmp_path):
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    _, got_scenes, got_durations, _, repairs = split_only(
        beats, scenes, durations, words, pool, lambda picture, line: Path(picture) == pool[9])
    assert got_scenes[9] == pool[9] and repairs[0]["picture"] == pool[9].name
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]


# ------------------------------------------------------------------ (b) no usable picture: the refusal as it was
@pytest.mark.parametrize("verdict", [False, None])
def test_with_no_picture_right_for_the_words_the_plan_and_the_refusal_stay(tmp_path, verdict):
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    snapshot = copy.deepcopy((beats, scenes, durations))
    got = split_only(beats, scenes, durations, words, pool, lambda picture, line: verdict)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == []
    assert (beats, scenes, durations) == snapshot
    assert scene_planner.reel_photo_coverage(got[1], got[2])["problems"] == [
        "a photograph on screen over 6 s: beat 9 6.1 s"]


def test_with_every_photo_in_use_the_refusal_stays(tmp_path):
    pool = photos(tmp_path / "topic", 8)
    words, beats, durations = narration([11] * 8 + [15], tail=0.16)
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool]
    got = split_only(beats, scenes, durations, words, pool, lambda picture, line: True)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == []


def test_a_plan_the_gate_refuses_for_another_reason_too_is_left_alone(tmp_path):
    """All or nothing: with a repeat as well, the run would fail anyway, so nothing is asked and nothing changes
    (the refusal names both problems, as before)."""
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    scenes[3] = scenes[1]
    asked = []
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, pool,
                                          lambda picture, line: asked.append(picture) or True)
    assert got[1] is scenes and got[4] == [] and asked == []
    assert [(u["beat"], u["reason"]) for u in got[5]] == [(9, "the gate has another problem too")]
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
    got_beats, got_scenes, got_durations, origin, repairs = split_only(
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
    got = split_only(beats, scenes, durations, words, pool, lambda picture, line: True)
    assert got[0] is beats and got[1] is scenes and got[4] == []


def test_two_long_stills_are_both_cut_and_numbered_as_the_video_is(tmp_path):
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 16, 11, 16])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, got_durations, origin, repairs = split_only(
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
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, pool,
                                          lambda picture, line: asked.append(picture) or True)
    assert got[0] is beats and got[1] is scenes and got[2] is durations
    assert (beats, scenes, durations) == snapshot and got[3] == list(range(9)) and got[4] == [] and asked == []
    assert got[5] == []                                                 # nothing was left unrepaired either


# ------------------------------------------------------------------ (e) only what the gate accepts
def test_a_copy_of_a_photo_on_screen_is_never_the_second_picture(tmp_path):
    """The pool's first unused file has the bytes of a photo already shown (the gate calls it a repeat): it is not
    even asked about; the next unused photo is taken."""
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path, spare=1)
    copy_of_second = tmp_path / "found" / "same_bytes.jpg"
    copy_of_second.parent.mkdir()
    copy_of_second.write_bytes(pool[1].read_bytes())
    asked = []
    _, got_scenes, got_durations, _, _ = split_only(
        beats, scenes, durations, words, [copy_of_second, *pool], lambda picture, line: asked.append(picture) or True)
    assert asked == [pool[8]] and got_scenes[9] == pool[8]
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["repeats"] == []
    # and with nothing but the copy unused: no repair
    got = split_only(beats, scenes, durations, words, [copy_of_second, *pool[:8]],
                                         lambda picture, line: True)
    assert got[1] is scenes and got[4] == []


def test_the_photos_fetched_for_the_beat_are_asked_about_first(tmp_path):
    """The look budget goes to the likeliest pictures: a photo found for this very beat is judged before the rest of
    the pool (as fit_to_lines orders its spares), one found for another beat is not moved up."""
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path, spare=4)
    asked = []
    line_beat = {pool[11]: 9, pool[10]: 3}                     # pool[11] was fetched for beat 9, the long one
    _, got_scenes, _, _, repairs = split_only(
        beats, scenes, durations, words, pool, lambda picture, line: asked.append(picture) or picture == pool[9],
        line_beat=line_beat)
    assert asked == [pool[11], pool[8], pool[9]] and got_scenes[9] == pool[9]
    asked.clear()
    _, got_scenes, _, _, _ = split_only(
        beats, scenes, durations, words, pool, lambda picture, line: asked.append(picture) or True,
        line_beat=line_beat)
    assert asked == [pool[11]] and got_scenes[9] == pool[11]   # one look, not four


# ------------------------------------------------------------------ (f) the records
def test_the_fit_report_and_the_other_records_follow_the_new_numbering(tmp_path):
    pool = photos(tmp_path / "topic", 9)
    words, beats, durations = narration([11, 16, 11, 11])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, _, origin, repairs = split_only(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert origin == [0, 1, 1, 2, 3]
    report = {"fits": [2, 3], "judged": 3, "swapped": [{"beat": 3, "from": "x.jpg", "to": pool[1].name}],
              "unshown": [{"beat": 4, "line": beats[3]["text"], "picture": pool[2].name, "fallback": "kept",
                           "reason": "r"}],
              "tiers": [{"beat": 3, "tier": "exact", "to": pool[1].name, "cascade": False}], "macro_drifts": [3]}
    fit = scene_planner.repaired_fit_report(report, origin, repairs)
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

    def picture_look(path, line, **kwargs):
        asked.append((Path(path).name, line))
        return {"checked": True, "shows": True, "intruder": "none",
                "line": "fits" if fits(Path(path).name) else "against",
                "burned_in_text": False, "reason": "r"}
    monkeypatch.setattr(main.beat_images, "picture_look", picture_look)
    return asked


def no_new_credit(shown):
    return [], "caption"


def test_the_render_stage_repairs_through_the_runs_picture_check_and_renumbers_the_fit_report(
        coordinator, monkeypatch, tmp_path):
    coord, saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: name == pool[9].name)
    fit = {"fits": [2, 9], "unshown": [], "stopped": ""}
    got_beats, got_scenes, got_durations, fit2, origin, repairs, credit, left = coord._repair_long_holds(
        "r1", {"id": "t", "title": "T"}, beats, scenes, durations, words, pool, fit, no_new_credit)
    assert credit is None and left == []                              # no credit came with the picture
    assert scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"] and got_scenes[9] == pool[9]
    # the move is asked about first (the neighbour's picture, judged wrong for its longer line), then the pool
    assert [name for name, _ in asked] == [pool[6].name, pool[8].name, pool[9].name]
    assert {line for _, line in asked[1:]} == {got_beats[9]["text"]}
    assert coord._held_looks == coord.HELD_CHECK_CALLS - 3 and len(saved) == 1   # the run's budget; verdicts kept
    assert fit2["fits"] == [2, 9, 10] and fit["fits"] == [2, 9]
    assert origin[-2:] == [8, 8] and repairs[0]["picture"] == pool[9].name


def test_the_render_stage_keeps_the_plan_when_the_looks_are_spent_or_the_model_is_down(
        coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: True)
    coord._held_looks = 0
    fit = {"fits": [2], "stopped": ""}
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool, fit, no_new_credit)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[3] is fit and got[5] == []
    coord._held_looks = None
    down = {"fits": [], "stopped": "the picture check could not run"}
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool, down, no_new_credit)
    assert got[1] is scenes and got[3] is down and asked == []


def test_the_render_stage_takes_no_photo_whose_credit_the_caption_has_no_room_for(
        coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    asked = looks(monkeypatch, lambda name: name in (pool[8].name, pool[9].name))   # no move: the split's case

    def credited(shown):   # the first unused photo's credit takes the caption past Instagram's limit; the next fits
        if pool[8] in shown:
            return [{"file": str(pool[8])}], "x" * 2201
        return ([{"file": str(pool[9])}], "x" * 2200) if pool[9] in shown else ([], "caption")
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool,
                                  {"fits": [], "stopped": ""}, credited)
    assert got[1][9] == pool[9] and [name for name, _ in asked] == [pool[6].name, pool[9].name]
    assert got[6] == ([{"file": str(pool[9])}], "x" * 2200)          # the caption that credits the picture taken


def test_the_render_stage_keeps_the_plan_when_the_repair_itself_fails(coordinator, monkeypatch, tmp_path):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)

    def broken(shown):
        raise OSError("credits unreadable")
    fit = {"fits": [], "stopped": ""}
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool, fit, broken)
    assert got[0] is beats and got[1] is scenes and got[3] is fit and got[5] == [] and got[6] is None
    assert got[7] == [{"beat": None, "seconds": None, "reason": "the repair itself failed (credits unreadable)"}]


def test_the_render_stage_files_the_picture_findings_under_the_new_beat_numbers(coordinator, monkeypatch, tmp_path):
    """The ledger's findings were filed before the cut (_hold_short_pool): they are closed and filed again, the
    beats after the split under the numbers the video has."""
    from src import improve
    coord, _saved = coordinator
    pool = photos(tmp_path / "topic", 5)
    words, beats, durations = narration([11, 16, 11, 11])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    looks(monkeypatch, lambda name: name == pool[3].name)       # no move: the split's case
    fit = {"fits": [2, 3], "stopped": "", "unshown": [
        {"beat": 4, "line": beats[3]["text"], "picture": pool[2].name, "fallback": "kept", "reason": "a wall"}]}
    improve._buffer.clear()
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool, fit, no_new_credit)
    assert got[4] == [0, 1, 1, 2, 3] and got[3]["unshown"][0]["beat"] == 5
    filed = [i["detail"] for i in improve._buffer if i["source"] == "picture_fit"]
    assert len(filed) == 1 and filed[0].startswith("beat 5: ")
    improve._buffer.clear()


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


def loop_stage(db, monkeypatch, tmp_path, pool, reports=(), map_beat=3):
    """The real render loop offline (tests/test_d16_graphic_repair._setup, the real gate): two photos, our map on
    beat `map_beat` (3: beside the long still, so no cut can move across words) and a last photo of 15 words
    (6.08 s); the planner places the pool's first three photos; `reports` are the video checks in order. Returns
    (renders, payload, run): run() executes the stage."""
    import main
    from tests.test_d16_graphic_repair import _setup
    words, beats, _durations = narration([11, 11, 11, 15], tail=0.16)

    def plan_of(media, feedback):
        plan = [pool[0], pool[1], pool[2]]
        plan.insert(map_beat - 1, next(m for m in media if m.name == "graphic_map.mp4"))
        return plan
    coord, renders, _start = _setup(db, monkeypatch, tmp_path, pool, plan_of, list(reports), real_gate=True)
    fixed_beats(monkeypatch, beats)
    monkeypatch.setattr(main, "plan_scenes", lambda beats_, media, feedback="", **k: (
        plan_of([Path(m) for m in media], feedback), [b["end"] - b["start"] for b in beats_], "n"))
    payload = {"title": "T", "caption": "Story.", "narration": " ".join(w["word"] for w in words)}
    from tests.stand_ins import recorded_lines
    recorded_lines(tmp_path / "run", [b["text"] for b in beats], words)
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
        [pool[0].name, pool[1].name, "graphic_map.mp4", pool[2].name, pool[3].name]]
    gate = payload["photo_coverage_gate"]
    assert gate["ok"] and gate["long_holds"] == [] and gate["photo_beats"] == 4 and gate["cuts_moved"] == []
    assert [(r["beat"], r["added_beat"], r["seconds"], r["picture"], r["tier"], r["from"])
            for r in gate["holds_repaired"]] == [(4, 5, 6.08, pool[3].name, "exact", pool[2].name)]
    assert len(payload["beat_times"]) == 5
    coverage = json.loads((tmp_path / "run" / pc.COVERAGE_FILE).read_text(encoding="utf-8"))["beats"]
    assert [(row["beat"], row["picture"], row["tier"]) for row in coverage[3:]] == [
        (4, pool[2].name, pc.EXACT), (5, pool[3].name, pc.EXACT)]
    assert " ".join(row["line"] for row in coverage) == payload["narration"]   # every word on a shot
    # no card section lists repairs: recorded beside the other self-healing actions (the probe shows them)
    assert payload["self_healing_actions"] == [{"attempt": 1, "holds_repaired": gate["holds_repaired"]}]


LAST_LINE = " ".join(f"w3x{j}" for j in range(8, 15))    # the loop's last beat, the second part of its split


def test_the_render_loop_refuses_as_before_when_no_picture_is_left(db, monkeypatch, tmp_path, caplog):
    from src.visual_engine import MissingAssetsError
    caplog.set_level(logging.INFO, logger="src.scene_planner")
    caplog.set_level(logging.INFO)
    pool = photos(tmp_path / "assets", 3, approved=False)          # every photo placed; none approved for a crop
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool)
    with pytest.raises(MissingAssetsError) as refusal:
        run()
    assert str(refusal.value) == ("Reel photo coverage: a photograph on screen over 6 s: beat 4 6.1 s. "
                                  "What to do: shorten the line said over that photo with Regenerate (Re-render "
                                  "keeps the script as it is), or add a photo in /photos that shows the end of the "
                                  "line. Then make the video again.")
    assert renders == [] and payload["photo_coverage_gate"]["holds_repaired"] == []
    assert payload["photo_coverage_gate"]["long_holds"] == [{"beats": [4], "seconds": 6.08}]
    # round 2: why it was left, in the gate's record and in the log
    reason = ("cut move: the shot beside it is not a still; split: 0 unused photo(s) asked about for "
              f"{scene_planner.clip(LAST_LINE, 60)!r}, 0 judged right")
    assert payload["photo_coverage_gate"]["holds_unrepaired"] == [{"beat": 4, "seconds": 6.08, "reason": reason}]
    assert [r.getMessage() for r in caplog.records if "was not repaired" in r.getMessage()] == [
        f"Beat 4: a still 6.08 s on screen was not repaired: {reason}."]


@pytest.mark.parametrize("state", ["the vision check is off", "the looks are spent"])
def test_the_render_loop_places_nothing_nobody_judged(db, monkeypatch, tmp_path, state):
    """Review round 1, finding 1: unused approved photos big enough for a punch-in, and nobody can look (the check
    is off, or the run's looks are spent). Nothing is placed, no crop is made, and the run is refused as before."""
    import main
    from src.visual_engine import MissingAssetsError
    pool = photos(tmp_path / "assets", 5, size=(1400, 2000))
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool)
    if state == "the vision check is off":
        monkeypatch.setattr(config, "PICTURE_VISION_CHECK", False)
    else:
        monkeypatch.setattr(main.PipelineCoordinator, "HELD_CHECK_CALLS", 0)
    with pytest.raises(MissingAssetsError) as refusal:
        run()
    cause = "Reel photo coverage: a photograph on screen over 6 s: beat 4 6.1 s"
    if state == "the vision check is off":
        assert str(refusal.value).startswith(cause + "; beat 1, 01_commons.jpg: has no confirmed match")
        assert "check the saved narration, timing and picture check" in str(refusal.value)
        assert [b["beat"] for b in payload["photo_coverage_gate"]["picture_lines"]] == [1, 2, 4]
    else:
        assert str(refusal.value) == (cause + ". What to do: shorten the line said over that photo with "
                                      "Regenerate (Re-render keeps the script as it is), or add a photo in "
                                      "/photos that shows the end of the line. Then make the video again.")
    assert renders == [] and payload["photo_coverage_gate"]["holds_repaired"] == []
    assert not (tmp_path / "run" / pc.DETAIL_DIR).exists() and "self_healing_actions" not in payload


def test_the_render_loop_tries_the_photo_fetched_for_the_long_beat_first(db, monkeypatch, tmp_path):
    """Finding 2: two spare topic photos come before it in the pool; the photo fetched for beat 4's line is the one
    placed, and the caption credits it."""
    import main
    pool = photos(tmp_path / "assets", 5, approved=False)
    found = tmp_path / "run" / "beat_images" / "beat04_1.jpg"
    found.parent.mkdir(parents=True)
    Image.fromarray(np.random.default_rng(99).integers(0, 256, (480, 270, 3), dtype=np.uint8)).save(found, "JPEG")
    credit = {"file": str(found), "title": "File:Found.jpg", "artist": "A. Nother", "license": "CC BY 4.0",
              "source_url": "https://example.org/found", "beat": 4}
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool)
    monkeypatch.setattr(main.beat_images, "source", lambda beats, topic, d, plan=None: ([found], [dict(credit)]))
    run()
    assert [name for name, _sha in renders[0]][3:] == [pool[2].name, found.name]
    assert payload["photo_coverage_gate"]["holds_repaired"][0]["picture"] == found.name
    assert [c["title"] for c in payload["beat_image_credits"]] == ["File:Found.jpg"]
    assert "A. Nother" in payload["caption"]


def test_the_render_loop_does_not_render_a_flagged_added_shot_again_unchanged(db, monkeypatch, tmp_path):
    """Finding 3 (D-16 on the plan after the split): the video check flags the added shot; the next plan, split
    again, shows the same photo on the same span, so there is no second render and the card says so."""
    from src.models import QAIssue, QAReport
    pool = photos(tmp_path / "assets", 4, approved=False)
    # a finding that does not withdraw the photo (one about a repeat: beat_images.wrong_subject_beats)
    flag = QAReport(summary="", issues=[QAIssue(beat=5, severity="major",
                                                issue="The photo looks like an identical reuse of an earlier shot.")])
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool, reports=[flag])
    run()
    assert len(renders) == 1 and [name for name, _sha in renders[0]][4] == pool[3].name
    assert f"Repair stopped: beat 5 ({pool[3].name})" in payload["scene_plan_note"]
    stopped = [a for a in payload["self_healing_actions"] if a.get("stopped")]
    assert [(a["attempt"], a["unchanged"][0]["beat"]) for a in stopped] == [(2, 5)]
    assert payload["photo_coverage_gate"]["holds_repaired"][0]["added_beat"] == 5      # the render shown: attempt 1's
    assert all(r.get("attempt") == 1 for r in payload.get("graphic_beats") or [])


# ------------------------------------------------------------------ round 2: the cut moved across words
# The dev run's last two beats as its voice timed them (word, start, seconds said): beat 10 from 40.12 s, beat 11
# from 44.80 s to the voice's end at 50.88 s: 6.08 s on one photograph.
REAL_WORDS = [("desserts.", 40.12, 1.0), ("Radiative", 41.28, 0.4), ("cooling", 41.76, 0.4), ("and", 42.24, 0.08),
              ("night", 42.4, 0.24), ("cold", 42.8, 0.16), ("produced", 43.04, 0.4), ("ice", 43.52, 0.32),
              ("using", 44.0, 0.16), ("only", 44.24, 0.16), ("the", 44.48, 0.16), ("sun", 44.8, 0.16),
              ("and", 45.04, 0.08), ("wind.", 45.2, 0.88), ("Yakhch\u0101ls", 46.16, 0.56), ("are", 46.8, 0.08),
              ("primarily", 46.96, 0.56), ("found", 47.6, 0.24), ("in", 47.92, 0.08), ("the", 48.08, 0.08),
              ("Dasht-e", 48.28, 0.28), ("Lut", 48.64, 0.4), ("and", 49.16, 0.12), ("Dasht-e-Kavir", 49.36, 0.72),
              ("deserts.", 50.16, 0.8)]


def real_case(tmp_path, tenth=None):
    """Eleven shots, our map then ten photos: nine beats of the helper's words up to 40.12 s, then the run's beats 10
    and 11 with its word timings. `tenth`: another shot for beat 10."""
    pool = photos(tmp_path / "topic", 12)
    words, beats, _ = narration([11] * 9)
    first = len(words)
    words += [{"word": w, "start": at, "dur": said} for w, at, said in REAL_WORDS]
    for lo, hi, start in ((first, first + 11, 40.12), (first + 11, len(words), 44.8)):
        beats.append({"start": start, "text": " ".join(w["word"] for w in words[lo:hi]), "word_span": [lo, hi]})
    for beat, nxt in zip(beats, beats[1:] + [{"start": 50.88}], strict=True):
        beat["end"] = nxt["start"]
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:10]]
    if tenth is not None:
        scenes[9] = tenth
    return pool, words, beats, scenes, [b["end"] - b["start"] for b in beats]


def test_the_real_runs_last_still_is_repaired_by_moving_its_cut_across_one_word_with_no_new_picture(tmp_path):
    pool, words, beats, scenes, durations = real_case(tmp_path)
    beats, durations, moves, before = plan_gate(beats, scenes, durations, words)
    assert moves == [] and durations[9:] == pytest.approx([4.68, 6.08])
    assert before["problems"] == ["a photograph on screen over 6 s: beat 11 6.1 s"]      # the run's refusal
    snapshot = copy.deepcopy((beats, scenes, durations))
    asked = []

    def check(picture, line):
        asked.append((Path(picture).name, line))
        return True
    got_beats, got_scenes, got_durations, origin, repairs, left = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, check)
    after = scene_planner.reel_photo_coverage(got_scenes, got_durations)
    assert after["ok"] and after["long_holds"] == [] and after["problems"] == []
    assert got_scenes == scenes and origin == list(range(11)) and left == []     # no picture and no beat added
    assert after["photo_beats"] == before["photo_beats"] and after["distinct"] == before["distinct"]
    # the sentence end (46.16 s) would leave beat 10 on screen 6.04 s; the smallest move is one word, "sun"
    assert got_durations[:9] == durations[:9] and got_durations[9:] == pytest.approx([4.92, 5.84])
    assert got_beats[9]["end"] == got_beats[10]["start"] == 45.04 and got_beats[10]["end"] == 50.88
    assert got_beats[9]["text"] == "desserts. Radiative cooling and night cold produced ice using only the sun"
    assert got_beats[10]["text"] == ("and wind. Yakhch\u0101ls are primarily found in the Dasht-e Lut and "
                                     "Dasht-e-Kavir deserts.")
    assert got_beats[9]["word_span"] == [99, 111] and got_beats[10]["word_span"] == [111, 124]
    every_word_on_one_shot(words, got_beats)
    assert sum(got_durations) == pytest.approx(sum(durations), abs=1e-6)                # no audio cut or stretched
    # both changed lines are judged, each under the picture it is now said over: the neighbour's first
    assert asked == [(pool[8].name, got_beats[9]["text"]), (pool[9].name, got_beats[10]["text"])]
    assert repairs == [{"kind": "cut moved across words", "beat": 11, "to_beat": 10, "seconds": 6.08,
                        "seconds_after": 5.84, "cut": 45.04, "neighbour_seconds": [4.68, 4.92], "words": "sun",
                        "lines": [got_beats[9]["text"], got_beats[10]["text"]]}]
    assert (beats, scenes, durations) == snapshot                                       # the caller's plan is kept


def test_a_cut_moves_to_a_sentence_end_within_reach_before_a_smaller_move(tmp_path):
    """The long beat's third word ends a sentence: the cut goes there (three words move) though one would do."""
    pool = photos(tmp_path / "topic", 4)
    words, beats, durations = narration([11, 11, 11, 16])              # the last: 6.4 s to the voice's end
    words[35]["word"] = "ended."
    beats[3]["text"] = " ".join(w["word"] for w in words[33:])
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, got_durations, _, repairs, _ = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert got_scenes == scenes and scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]
    assert repairs[0]["words"].split()[-1] == "ended." and len(repairs[0]["words"].split()) == 3
    assert got_durations[2:] == pytest.approx([4.4 + 3 * STEP, 6.4 - 3 * STEP])
    every_word_on_one_shot(words, got_beats)


def test_a_cut_after_a_long_still_moves_earlier_when_the_shot_before_it_is_no_still(tmp_path):
    """Mid-video, a graphic before it: its last word goes to the photo after it."""
    pool = photos(tmp_path / "topic", 4)
    words, beats, durations = narration([11, 16, 11, 11])              # beat 2: 6.4 s
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool[:3]]
    got_beats, got_scenes, got_durations, _, repairs, _ = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert got_scenes == scenes and scene_planner.reel_photo_coverage(got_scenes, got_durations)["ok"]
    assert (repairs[0]["beat"], repairs[0]["to_beat"], repairs[0]["words"]) == (2, 3, "w1x15")
    assert got_durations == pytest.approx([4.4, 6.0, 4.8, durations[3]])
    assert got_beats[2]["text"].split()[0] == "w1x15" and got_beats[0] == beats[0]     # the graphic's time is its own
    every_word_on_one_shot(words, got_beats)


@pytest.mark.parametrize("verdict", [False, None])
@pytest.mark.parametrize("line", ["the neighbour's longer line", "the still's shorter line"])
def test_a_changed_line_not_judged_right_moves_no_cut_and_the_split_is_tried(tmp_path, line, verdict):
    pool, words, beats, scenes, durations = real_case(tmp_path)
    refused = pool[8] if line == "the neighbour's longer line" else pool[9]
    asked = []

    def check(picture, said):
        asked.append(Path(picture).name)
        return verdict if picture == refused else True
    got_beats, got_scenes, got_durations, origin, repairs, left = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, check)
    assert [r["kind"] for r in repairs] == ["split"] and left == []
    assert got_scenes == [*scenes, pool[10]] and origin[-2:] == [10, 10]
    assert got_durations[:10] == durations[:10]                          # no cut moved: beat 10 as it was
    assert got_beats[9] == beats[9]
    assert asked == ([pool[8].name] if refused == pool[8] else [pool[8].name, pool[9].name]) + [pool[10].name]
    # and with no unused photo either: the plan as it was, and why
    used = pool[:10]
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, used, check)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == []
    how = "could not be judged" if verdict is None else "was judged wrong"
    assert got[5] == [{"beat": 11, "seconds": 6.08, "unjudged": int(verdict is None), "reason": (
        f"cut move: beat {10 if refused == pool[8] else 11}'s picture ({refused.name}) {how} for its line after "
        f"the move; split: 0 unused photo(s) asked about for {scene_planner.clip(got_beats[11]['text'], 60)!r}, "
        "0 judged right")}]


def test_a_graphic_beside_the_long_still_takes_none_of_its_words(tmp_path):
    pool, words, beats, scenes, durations = real_case(tmp_path, tenth=Path("graphics") / "graphic_timeline.mp4")
    asked = []
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, [*pool[:8], pool[9]],
                                          lambda picture, line: asked.append(picture) or True)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == [] and asked == []
    assert got[5][0]["reason"].startswith("cut move: the shot beside it is not a still; split: 0 unused photo(s)")
    # with an unused photo the still is split: the graphic's own time is never changed
    got_beats, got_scenes, got_durations, _, repairs, left = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    assert [r["kind"] for r in repairs] == ["split"] and left == [] and got_durations[9] == durations[9]
    assert got_beats[9] == beats[9] and got_scenes[9] == scenes[9]


def test_a_neighbour_the_words_would_keep_on_screen_past_the_limit_takes_none(tmp_path):
    """The photo before the long still already runs 5.9 s: one more word (0.4 s) would put it over the limit, so
    no cut moves; the split is tried and, with no unused photo, the plan and the refusal stay."""
    pool = photos(tmp_path / "topic", 3)
    words, beats, durations = narration([11, 11, 14, 15], tail=0.16, pauses={(2, 6): 0.3})
    scenes = [tmp_path / "graphics" / "graphic_map.mp4", *pool]
    assert durations[2:] == pytest.approx([5.9, 6.08])
    asked = []
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, pool,
                                          lambda picture, line: asked.append(picture) or True)
    assert got[0] is beats and got[1] is scenes and got[2] is durations and got[4] == [] and asked == []
    assert got[5][0]["reason"].startswith(
        "cut move: the still beside it would pass the limit (or the gate finds another problem); split: ")
    assert scene_planner.reel_photo_coverage(got[1], got[2])["problems"] == [
        "a photograph on screen over 6 s: beat 4 6.1 s"]


def test_the_fit_report_after_a_moved_cut_holds_both_beats_as_fits_under_their_new_lines(tmp_path):
    pool, words, beats, scenes, durations = real_case(tmp_path)
    got_beats, got_scenes, _, origin, repairs, _ = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    report = {"fits": [2, 3], "judged": 9, "macro_drifts": [9, 4], "unshown": [
        {"beat": 10, "line": beats[9]["text"], "picture": pool[8].name, "fallback": "kept", "reason": "r"},
        {"beat": 5, "line": beats[4]["text"], "picture": pool[3].name, "fallback": "kept", "reason": "r"}]}
    fit = scene_planner.repaired_fit_report(report, origin, repairs)
    assert fit["fits"] == [2, 3, 10, 11] and [u["beat"] for u in fit["unshown"]] == [5]
    assert fit["macro_drifts"] == [4] and report["fits"] == [2, 3] and len(report["unshown"]) == 2
    rows = pc.coverage(got_beats, got_scenes, fit)
    assert [(r["beat"], r["picture"], r["tier"], r["line"]) for r in rows[9:]] == [
        (10, pool[8].name, pc.EXACT, got_beats[9]["text"]), (11, pool[9].name, pc.EXACT, got_beats[10]["text"])]


def test_a_moved_beat_a_cascade_tier_filled_keeps_its_disclosure_under_the_new_line(tmp_path):
    """Review round 2, S1: beat 10 shows a detail the cascade placed. After the move it is still that detail: the
    card's row stays (with the line now said over it), it is no fit, and its coverage row agrees."""
    pool, words, beats, scenes, durations = real_case(tmp_path)
    got_beats, got_scenes, _, origin, repairs, _ = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, lambda picture, line: True)
    report = {"fits": [2], "judged": 9, "tiers": [{"beat": 10, "tier": pc.DETAIL_CROP, "to": pool[8].name,
                                                   "cascade": True}],
              "unshown": [{"beat": 10, "line": beats[9]["text"], "picture": pool[8].name,
                           "fallback": "detail_crop", "reason": "r"},
                          {"beat": 11, "line": beats[10]["text"], "picture": pool[9].name, "fallback": "kept",
                           "reason": "r"}]}
    fit = scene_planner.repaired_fit_report(report, origin, repairs)
    assert fit["fits"] == [2, 11]                                       # the fill is never listed as a fit
    assert fit["unshown"] == [{**report["unshown"][0], "line": got_beats[9]["text"]}]
    assert report["unshown"][0]["line"] == beats[9]["text"]             # the caller's report is not written to
    row = pc.coverage(got_beats, got_scenes, fit)[9]
    assert (row["beat"], row["tier"], row["line"]) == (10, pc.DETAIL_CROP, got_beats[9]["text"])


def test_a_move_that_gives_the_hook_words_is_judged_like_any_other(tmp_path):
    """Review round 2, N1: the hook is the still beside a long second beat. Its picture is asked about under its
    longer line; True moves the cut, anything else leaves the hook as it was."""
    pool = photos(tmp_path / "topic", 3)
    words, beats, durations = narration([11, 16, 11, 11])              # beat 2: 6.4 s
    scenes = [pool[0], pool[1], tmp_path / "graphics" / "graphic_map.mp4", pool[2]]
    asked = []

    def check(picture, line):
        asked.append((Path(picture).name, line))
        return True
    got_beats, got_scenes, got_durations, _, repairs, _ = scene_planner.repair_long_holds(
        beats, scenes, durations, words, pool, check)
    assert got_scenes == scenes and (repairs[0]["beat"], repairs[0]["to_beat"], repairs[0]["words"]) == (2, 1, "w1x0")
    assert got_durations == pytest.approx([4.8, 6.0, 4.4, durations[3]])
    assert asked == [(pool[0].name, got_beats[0]["text"]), (pool[1].name, got_beats[1]["text"])]
    assert got_beats[0]["text"].split()[-1] == "w1x0"
    got = scene_planner.repair_long_holds(beats, scenes, durations, words, pool, lambda picture, line: None)
    assert got[0] is beats and got[2] is durations and got[4] == []
    assert got[5][0]["reason"].startswith(f"cut move: beat 1's picture ({pool[0].name}) could not be judged")


def test_the_render_stage_says_why_a_long_still_was_left_when_the_looks_are_spent(
        coordinator, monkeypatch, tmp_path, caplog):
    coord, _saved = coordinator
    pool, words, beats, scenes, durations = last_beat_plan(tmp_path)
    looks(monkeypatch, lambda name: True)
    coord._held_looks = 0
    caplog.set_level(logging.INFO)
    got = coord._repair_long_holds("r1", {"id": "t"}, beats, scenes, durations, words, pool,
                                   {"fits": [], "stopped": ""}, no_new_credit)
    line = scene_planner.clip(" ".join(w["word"] for w in words[-7:]), 60)
    reason = (f"cut move: beat 8's picture ({pool[6].name}) could not be judged for its line after the move; "
              f"split: 2 unused photo(s) asked about for {line!r}, 0 judged right (the run's looks are spent)")
    assert got[1] is scenes and got[7] == [{"beat": 9, "seconds": 6.08, "reason": reason}]
    assert [r.getMessage() for r in caplog.records if "was not repaired" in r.getMessage()] == [
        f"Beat 9: a still 6.08 s on screen was not repaired: {reason}."]


def test_the_render_loop_renders_the_moved_cut_and_records_it(db, monkeypatch, tmp_path):
    """The real loop: a photo beside the long last still takes its first word; three photos, no fourth needed."""
    pool = photos(tmp_path / "assets", 3, approved=False)
    renders, payload, run = loop_stage(db, monkeypatch, tmp_path, pool, map_beat=2)
    run()
    assert [[name for name, _sha in render] for render in renders] == [
        [pool[0].name, "graphic_map.mp4", pool[1].name, pool[2].name]]
    gate = payload["photo_coverage_gate"]
    assert gate["ok"] and gate["long_holds"] == [] and gate["holds_unrepaired"] == []
    assert [(r["kind"], r["beat"], r["to_beat"], r["seconds"], r["seconds_after"], r["neighbour_seconds"],
             r["words"]) for r in gate["holds_repaired"]] == [
        ("cut moved across words", 4, 3, 6.08, 5.68, [4.4, 4.8], "w3x0")]
    assert payload["self_healing_actions"] == [{"attempt": 1, "holds_repaired": gate["holds_repaired"]}]
    times = payload["beat_times"]
    assert len(times) == 4 and times[3]["start"] == pytest.approx(13.2 + STEP)   # the cut the render shows
    coverage = json.loads((tmp_path / "run" / pc.COVERAGE_FILE).read_text(encoding="utf-8"))["beats"]
    assert coverage[2]["line"].split()[-1] == "w3x0" and coverage[3]["line"].split()[0] == "w3x1"
    assert " ".join(row["line"] for row in coverage) == payload["narration"]    # every word on a shot
