"""rc98: a Reel's plan is not refused, with its script and voice paid for, for one line no photo can show.

The recorded cases (tests/fixtures/rc98_refused_plans.json: the voice's words with their times and the cuts of four
development runs the plan gate ended): a line held over 9.4 s, and three photos shown twice. The photos are noise; which
of them shows which line is as the runs' own checks had it. No model and no network: every look is a stub."""
import itertools
import json
from pathlib import Path

import pytest

from src import beat_images, config, fewer_shots, scene_planner
from src import picture_coverage as pc
from tests.test_stab_standin import make_set

CASES = json.loads((Path(__file__).parent / "fixtures" / "rc98_refused_plans.json").read_text(encoding="utf-8"))
LIMIT = config.REEL_PHOTO_HOLD_MAX


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 20)
    monkeypatch.setattr(pc, "locate_feature", lambda *a, **k: None)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def plan(tmp_path, topic: str, shown: list[int | None]):
    """(beats, scenes, durations, words): photo n of the set on each beat, None a graphic."""
    case = CASES[topic]
    words = [{"word": w, "start": at, "dur": length} for w, at, length in case["words"]]
    pool = make_set(tmp_path / "topic", [(f"Photo {i}.jpg", "Shows it.", "yes", True) for i in range(12)],
                    size=(90, 160))
    graphic = tmp_path / "graphic_timeline.mp4"
    graphic.write_bytes(b"clip")
    beats = []
    for start, end in itertools.pairwise([*case["cuts"], case["total"]]):
        said = scene_planner._spoken(words, start, end)
        beats.append({"start": start, "end": end, "text": " ".join(words[i]["word"] for i in said),
                      "word_span": [said[0], said[-1] + 1]})
    beats = scene_planner._worded(beats, words)
    return beats, [graphic if n is None else pool[n] for n in shown], [b["end"] - b["start"] for b in beats], words


def judge(_beats, scenes, durations):
    return scene_planner.reel_photo_coverage(scenes, durations)


def holds(beats, scenes, durations, words, made):
    """Every word is said once, in order, over a shot within the limit; the graphics and the hook are as they were."""
    after, shown, seconds, _where, _rows = made
    assert " ".join(b["text"] for b in after) == " ".join(w["word"] for w in words)
    assert all(abs(b["end"] - b["start"] - s) < 1e-6 and s <= LIMIT + 1e-6 for b, s in zip(after, seconds, strict=True))
    assert after[0]["start"] == beats[0]["start"] and after[-1]["end"] == beats[-1]["end"]
    assert all(a["end"] == b["start"] for a, b in itertools.pairwise(after))
    assert after[0] == beats[0] and shown[0] == scenes[0] and set(shown) == set(scenes)
    kept = [(b["start"], b["end"]) for b, p in zip(beats, scenes, strict=True) if p.suffix == ".mp4"]
    assert [(b["start"], b["end"]) for b, p in zip(after, shown, strict=True) if p.suffix == ".mp4"] == kept
    for b in after:
        first, end = b["word_span"]
        assert b["text"] == " ".join(w["word"] for w in words[first:end]) and len(b["words"]) == end - first
    assert judge(after, shown, seconds)["ok"]


ISLAND = [0, 1, None, 2, 3, 4, 5, 6, 7, 7, 8]          # beat 10 held beat 9's map
RIVERS = [0, None, 1, 2, 0, 3, 4, 5, None, 6, 7]       # beat 5 showed the opening again


def test_the_held_line_is_said_over_the_maps_beside_it(tmp_path):
    """The case: "proved the peninsula was unbroken. Fellow Jesuit ..." had no picture of its own; the map before it is
    his map, the sheet after it shows it too. One shot fewer, no picture added."""
    beats, scenes, durations, words = plan(tmp_path, "island_of_california", ISLAND)
    asked = []
    before = judge(beats, scenes, durations)
    assert before["repeats"] == [{"beat": 10, "first": 9}] and before["long_holds"][0]["seconds"] == pytest.approx(9.44)
    made = fewer_shots.recut(beats, scenes, durations, words, set(range(11)) - {9}, judge,
                             lambda p, line: asked.append((p.name, line)) or True)
    holds(beats, scenes, durations, words, made)
    after, _shown, _seconds, where, rows = made
    assert [b["text"] for b in after[-2:]] == [
        "Overland expeditions to the Colorado River delta by Eusebio Francisco Kino proved the peninsula",
        "was unbroken. Fellow Jesuit Marko Anton Kappus transmitted Kino's map to Europe."]
    assert after[:8] == beats[:8] and where == [*range(9), 9, 9] and rows[0]["over"] == [9, 10]
    assert [line for _p, line in asked] == [after[-1]["text"]]     # only the photo that comes in early is asked about


def test_nobody_to_ask_a_word_or_two_early_is_no_claim_but_a_no_is_a_no(tmp_path):
    beats, scenes, durations, words = plan(tmp_path, "island_of_california", ISLAND)
    fits = set(range(11)) - {9}
    assert fewer_shots.recut(beats, scenes, durations, words, fits, judge) is not None
    asked = []
    made = fewer_shots.recut(beats, scenes, durations, words, fits, judge, lambda p, line: asked.append(line) or False)
    holds(beats, scenes, durations, words, made)
    assert asked and not set(asked) & {b["text"] for b in made[0]}
    assert made[0][-1]["text"] == "Fellow Jesuit Marko Anton Kappus transmitted Kino's map to Europe."


def test_a_photo_shown_again_later_gives_its_words_to_its_neighbours(tmp_path):
    beats, scenes, durations, words = plan(tmp_path, "toxic_rivers_first_emperor", RIVERS)
    asked = {}
    made = fewer_shots.recut(beats, scenes, durations, words, set(range(11)) - {4}, judge,
                             lambda p, line: asked.setdefault((p.name, line), True))
    holds(beats, scenes, durations, words, made)
    assert made[4][0]["beat"] == 5 and scenes[0] == made[1][0]


@pytest.mark.parametrize("topic, shown, gone", [
    ("borobudur", [0, None, 0, 1, 2, None, 3, 4, 5, 6], 2),             # 10.7 s for one photo
    ("roman_dodecahedra", [0, 1, 2, 3, 4, 5, 6, 6, None, 7, 8], 7)])    # 10.3 s, a graphic behind it
def test_where_the_photos_beside_it_have_no_time_left_nothing_changes(tmp_path, topic, shown, gone):
    beats, scenes, durations, words = plan(tmp_path, topic, shown)
    assert not judge(beats, scenes, durations)["ok"]
    assert fewer_shots.recut(beats, scenes, durations, words, set(range(len(beats))) - {gone}, judge,
                             lambda p, line: True) is None


def test_no_number_is_cut_from_its_era_and_no_name_in_two_where_it_can_be_helped(tmp_path):
    beats, scenes, durations, words = plan(tmp_path, "toxic_rivers_first_emperor", RIVERS)
    made = fewer_shots.recut(beats, scenes, durations, words, set(range(11)) - {4}, judge, lambda p, line: True)
    wholes = scene_planner.spoken_wholes(words)
    assert all(b["word_span"][0] - 1 not in wholes for b in made[0][1:])


def test_a_landscape_video_and_a_plan_without_a_problem_are_left_alone(tmp_path, monkeypatch):
    beats, scenes, durations, words = plan(tmp_path, "island_of_california", [0, 1, None, *range(2, 10)])
    assert fewer_shots.recut(beats, scenes, durations, words, set(), judge) is None
    beats, scenes, durations, words = plan(tmp_path, "island_of_california", ISLAND)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 3840)
    assert fewer_shots.recut(beats, scenes, durations, words, set(), judge) is None


# ------------------------------------------------------------------ the run
def test_the_run_goes_on_and_the_card_says_what_the_line_shows(tmp_path, monkeypatch, db):
    """main._hold_short_pool, as the render loop calls it: before, the plan it gave was refused."""
    from main import PipelineCoordinator
    monkeypatch.setattr("src.config.OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(beat_images, "picture_look", lambda p, q, size=512, ask=None: {
        "checked": True, "shows": pc.DETAIL_DIR not in Path(p).parts, "burned_in_text": False, "reason": "stub"})
    beats, scenes, durations, words = plan(tmp_path, "island_of_california", ISLAND)
    beats[9]["visual"] = pc.NAMED_SUBJECT
    line = beats[9]["text"]
    fit = {"fits": [2, 4, 5, 6, 7, 8, 9, 11], "stopped": "", "macro_drifts": [9],
           "held": [{"beat": 10, "from": "x.jpg", "to": scenes[8].name}],
           "unshown": [{"beat": 10, "line": line, "picture": "x.jpg", "reason": "r", "fallback": "held",
                        "hold_refused": "no_stand_in"}]}

    def planned(**more):
        return PipelineCoordinator(db)._hold_short_pool(
            "r1", {"id": "t", "title": "The Island"}, beats, scenes, durations, fit, 9,
            settle={"pool": sorted(set(scenes) - {scenes[2]}), "judged": None, "line_beat": {}, **more})
    assert not judge(*planned()[:3])["ok"]                                   # without the voice's words: as before
    after, shown, seconds, report, held, where = planned(words=words)
    assert judge(after, shown, seconds)["ok"] and len(after) == 10 and where == [*range(9), 9, 9]
    assert held["repeats"] == [] and held["shared"][0]["line"] == line
    row = report["unshown"][0]
    assert row["fallback"] == fewer_shots.SHARED and row["line"] == line and "hold_refused" not in row
    assert report["held"] == [] and report["macro_drifts"] == [] and report["fits"] == [2, 4, 5, 6, 7, 8, 9, 10]
    assert "the shots before and after it are held over it" in scene_planner.fit_note(report)
    assert planned(words=words, judged={"failed": {}, "passed": set()})[1] == shown
    kept = PipelineCoordinator(db)._hold_short_pool("r1", {"id": "t", "title": "The Island"}, beats, scenes, durations,
                                                    fit, 9, storyboard=True, settle={"pool": [], "words": words})
    assert kept[1] == scenes                                                 # an approved storyboard is yours


def test_the_render_loop_gives_the_voice_s_words():
    assert '"judged": judged, "words": words,' in (Path(__file__).resolve().parents[1] / "main.py").read_text(
        encoding="utf-8")


# ------------------------------------------------------------------ a closer part of the photo that shows the line
def closer_case(tmp_path, monkeypatch, shows: bool, named: str = ""):
    """Borobudur's plan: the line needs the whole temple, whose photo opens the video; no neighbour has time left."""
    beats, scenes, durations, words = plan(tmp_path, "borobudur", [0, None, 0, 1, 2, None, 3, 4, 5, 6])
    run = tmp_path / "run"
    run.mkdir()
    line = beats[2]["text"]
    (run / "picture_lines.json").write_text(json.dumps({"verdicts": [
        {"sentence": line, "visual": pc.NAMED_SUBJECT, "photo": 1}], "photos": [{"file": named or scenes[0].name}]}),
        encoding="utf-8")
    asked = []

    def look(path, query, size=512, ask=None):
        asked.append((Path(path).parent.parent.name == pc.DETAIL_DIR, str(query)))
        return {"checked": True, "shows": shows, "burned_in_text": False, "reason": "stub"}
    monkeypatch.setattr(beat_images, "picture_look", look)
    fit = {"fits": [], "stopped": "", "unshown": [{"beat": 3, "line": line, "picture": scenes[0].name, "reason": "r",
                                                   "fallback": "held", "hold_refused": "no_stand_in"}]}
    shown, report = scene_planner.settle_repeats(beats, scenes, durations, fit, sorted({p for p in scenes if
                                                 p.suffix == ".jpg"}), None, "Borobudur", work_dir=run)
    return line, scenes, durations, shown, report, asked, run


def test_a_closer_part_of_the_photo_named_for_the_line_takes_the_beat(tmp_path, monkeypatch):
    line, scenes, durations, shown, report, asked, run = closer_case(tmp_path, monkeypatch, True)
    assert pc.is_detail_crop(shown[2]) and scene_planner.picture_id(shown[2]) == scene_planner.picture_id(scenes[0])
    assert scene_planner.reel_photo_coverage(shown, durations)["ok"]
    assert asked[-1] == (True, line)                       # the part itself is asked whether it shows the line
    assert report["unshown"][0]["fallback"] == pc.DETAIL_CROP and pc.refused_sources(run) == set()


def test_no_part_that_does_not_show_the_line_and_none_of_a_photo_nobody_named(tmp_path, monkeypatch):
    _line, scenes, _d, shown, report, _asked, run = closer_case(tmp_path, monkeypatch, False)
    assert shown == scenes and not list(run.rglob("*.png")) and report["unshown"][0]["fallback"] == "held"
    assert pc.refused_sources(run) == set()                # a no for one line says nothing of the topic


def test_a_photo_not_named_for_the_line_is_not_cut_for_it(tmp_path, monkeypatch):
    _line, scenes, _d, shown, _report, asked, _run = closer_case(tmp_path, monkeypatch, True, named="other.jpg")
    assert shown == scenes and asked == []
