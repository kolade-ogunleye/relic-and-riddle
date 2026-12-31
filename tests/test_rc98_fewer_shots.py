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
    monkeypatch.setattr(beat_images, "picture_look", lambda p, q, size=512, ask=None, **_k: {
        "checked": True, "shows": pc.DETAIL_DIR not in Path(p).parts, "burned_in_text": False, "reason": "stub",
        "intruder": "none",
        "line": "against" if pc.DETAIL_DIR in Path(p).parts else "fits", "something_to_see": True, "cut_off": False})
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
    assert db.get_setting("short-for-a-line:t") == line   # more of its pictures are looked for at night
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


def test_the_photos_beside_it_come_before_a_detail_and_a_detail_where_they_have_no_time(tmp_path, monkeypatch, db):
    """First Emperor: a detail of another photo (a block of earth) took the beat although the photos beside it had the
    time. Borobudur's had none: its detail, where the look passes one, stays the way out."""
    from main import PipelineCoordinator
    monkeypatch.setattr("src.config.OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(beat_images, "picture_look", lambda p, q, size=512, ask=None, **_k: {
        "checked": True, "shows": True, "burned_in_text": False, "reason": "stub", "intruder": "none", "line": "fits",
        "something_to_see": True, "cut_off": False})
    for topic, shown, gone in (("toxic_rivers_first_emperor", RIVERS, 5),
                               ("borobudur", [0, None, 0, 1, 2, None, 3, 4, 5, 6], 3)):
        beats, scenes, durations, words = plan(tmp_path / topic, topic, shown)
        beats[gone - 1]["visual"] = pc.ABSTRACT
        pool = sorted((tmp_path / topic / "topic").glob("*.jpg"))
        fit = {"fits": [b for b in range(2, len(beats) + 1) if b != gone and shown[b - 1] is not None], "stopped": "",
               "unshown": []}
        after, now, seconds, report, held, _where = PipelineCoordinator(db)._hold_short_pool(
            "r" + topic, {"id": "t", "title": "The place"}, beats, scenes, durations, fit, 9,
            settle={"pool": pool, "judged": None, "line_beat": {}, "words": words})
        assert judge(after, now, seconds)["ok"] and held["repeats"] == []
        details = [p for p in now if pc.is_detail_crop(p)]
        assert (len(after), len(details)) == ((10, 0) if topic != "borobudur" else (10, 1)), topic
        assert bool(report.get("shared")) == (topic != "borobudur")


def test_the_real_render_loop_renders_the_plan_it_would_have_refused(tmp_path, monkeypatch, db):
    """The whole loop offline: the planner holds beat 3's photo on beat 4; one render, four shots, the gate content."""
    import main
    from tests.test_d16_graphic_repair import _setup
    from tests.test_rc93_filler import photos, timed
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)
    monkeypatch.setattr(beat_images, "source_gaps", lambda *a, **k: pytest.fail("a search nobody needed"))
    pool = photos(tmp_path / "assets", 3, "Shows the mortar.")
    lines = ["The opening is here.", "It heals very well.", "A bare line here", "that goes on. And it",
             "holds quite fast."]
    beats, words = timed(lines, [4.0, 5.0, 3.5, 3.5, 4.0])

    def plan_of(media, _feedback):
        graphic = next(Path(m) for m in media if Path(m).name == "graphic_map.mp4")
        return [pool[0], graphic, pool[1], pool[1], pool[2]]
    coord, renders, _start = _setup(db, monkeypatch, tmp_path, pool, plan_of, [], real_gate=True)
    monkeypatch.setattr(main, "segment_beats", lambda *a, **k: [dict(b) for b in beats])
    monkeypatch.setattr(main, "plan_scenes", lambda beats_, media, feedback="", **k: (
        plan_of(media, feedback), [b["end"] - b["start"] for b in beats_], "n"))
    payload = {"title": "T", "caption": "Story.", "narration": " ".join(lines)}
    from tests.stand_ins import recorded_lines
    recorded_lines(tmp_path / "run", [*lines[:2], "A bare line here that goes on.", "And it holds quite fast."], words)
    db.create_run("r_cut", "01_topic")
    coord._render_approve_publish({"id": "01_topic", "title": "The site"}, "r_cut", tmp_path / "run", payload,
                                  list(pool), pool[0], tmp_path / "v.mp3", tmp_path / "bed.wav", words,
                                  beats[-1]["end"], True, True, None)
    assert len(renders) == 1 and [n for n, _sha in renders[0]] == [
        pool[0].name, "graphic_map.mp4", pool[1].name, pool[2].name]
    assert payload["photo_coverage_gate"]["ok"] and payload["picture_hold"]["shared"][0]["beat"] == 4
    assert " ".join(b["line"] for b in pc.load(tmp_path / "run")["beats"]) == " ".join(lines)


# ------------------------------------------------------------------ the review's points
def test_a_name_or_a_number_never_comes_early_unasked(tmp_path):
    """"Terracotta warriors" over the horses: with nobody to ask no photo comes in early for a name."""
    beats, scenes, durations, words = plan(tmp_path, "toxic_rivers_first_emperor", RIVERS)
    fits = set(range(11)) - {4}
    for ask in (None, lambda p, line: None):
        made = fewer_shots.recut(beats, scenes, durations, words, fits, judge, ask)
        if made is None:
            continue
        for b, p in zip(made[0], made[1], strict=True):
            own = beats[scenes.index(p)]["word_span"]
            early = [w["word"] for w in words[b["word_span"][0]:own[0]]]
            sentence = " ".join(w["word"] for w in words[:own[0]])[-1:] in ".!?"
            assert not early or not sentence or not any(c[:1].isupper() or c[:1].isdigit() for c in early), early
    assert fewer_shots._names([{"word": w} for w in ("is", "Kino's")], 0, 2)
    assert fewer_shots._names([{"word": "1705"}], 0, 1) and not fewer_shots._names([{"word": "unbroken."}], 0, 1)


def test_a_photo_that_would_stay_long_into_another_sentence_is_asked_about_and_a_yes_comes_first(tmp_path):
    n = 0
    for topic in CASES:
        count = len(CASES[topic]["cuts"])
        for k in range(2, count):
            shown = [*range(count)]
            shown[k] = shown[k - 1]
            beats, scenes, durations, words = plan(tmp_path / f"{topic}{k}", topic, shown)
            fits, asked = set(range(count)) - {k}, []
            free = fewer_shots.recut(beats, scenes, durations, words, fits, judge)
            wary = fewer_shots.recut(beats, scenes, durations, words, fits, judge,
                                     lambda p, line, asked=asked: asked.append(line) or None)
            assert (free is None) == (wary is None)            # without an answer it is as before
            for b, p in zip(*(free or ((), ()))[:2], strict=True):
                own = beats[scenes.index(p)]
                if b["end"] - own["end"] > 3.2 and own["text"].endswith("."):
                    n += 1
                    assert b["text"] in asked                  # long into the next sentence: asked about
                    sure = fewer_shots.recut(beats, scenes, durations, words, fits, judge, lambda p, line: True)
                    assert sure is not None
    assert n


def test_two_lines_given_away_each_name_the_shots_that_carry_them(tmp_path):
    seen = 0
    for topic in ("island_of_california", "toxic_rivers_first_emperor"):
        for i, j in ((3, 6), (3, 9), (4, 7), (4, 9), (5, 8), (5, 9), (6, 9), (7, 10)):
            shown = list(range(11))
            shown[i], shown[j] = shown[i - 1], shown[j - 1]
            beats, scenes, durations, words = plan(tmp_path / f"{topic}{i}-{j}", topic, shown)
            made = fewer_shots.recut(beats, scenes, durations, words, set(range(11)) - {i, j}, judge, lambda p, x: True)
            if not made or len(made[4]) < 2:
                continue
            seen += 1
            for row in made[4]:
                first, end = beats[row["beat"] - 1]["word_span"]
                assert row["beat"] - 1 in (i - 1, i, j - 1, j) and row["over"] == [
                    n + 1 for n, b in enumerate(made[0]) if max(first, b["word_span"][0]) < min(end, b["word_span"][1])]
    assert seen


def test_a_topic_that_lacked_a_picture_is_looked_for_at_night_once_and_not_while_you_hold_it(tmp_path, monkeypatch, db):
    import main
    from src import asset_pipeline as ap
    from src import recovery
    from src.credits import load_credits
    monkeypatch.setattr(ap, "ASSETS_DIR", tmp_path)
    topic = db.get_topic_by_id("01_topic")
    make_set(tmp_path / "01_topic", [(f"P{i}.jpg", "Shows it.", "yes", True) for i in range(13)])
    now = ap.datetime.now(ap.UTC)
    record = load_credits(tmp_path / "01_topic")
    ap.save_credits(tmp_path / "01_topic", {**record, "pool_fetched_at": (now - ap.timedelta(days=5)).isoformat()})
    assert not ap.refresh_due(load_credits(tmp_path / "01_topic"))         # 13 photos: enough, as before
    asked = []
    monkeypatch.setattr(ap, "ensure_pool", lambda t, **k: asked.append((t["id"], k)))
    db.set_setting(recovery.SHORT_FOR_A_LINE + "01_topic", "the line")
    db.record_topic_status("01_topic", "pending_approval")
    assert main.look_for_a_line(db) == "" and asked == []                  # a video of it waits for you
    db.record_topic_status("01_topic", "failed")
    assert main.look_for_a_line(db) == topic["id"] and asked == [("01_topic", {"refresh": True})]
    due = load_credits(tmp_path / "01_topic")
    assert ap.refresh_due(due) and not ap.refresh_due({**due, "reviewed_by": "operator"})
    assert not ap.refresh_due({**due, "pool_fetched_at": (now + ap.timedelta(minutes=5)).isoformat()})
    assert main.look_for_a_line(db) == "" and len(asked) == 1
