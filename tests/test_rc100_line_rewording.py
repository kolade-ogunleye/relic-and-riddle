"""rc100: a run is not given up for one line without a photo before that line was said again, once, toward one the topic
has. The case is a development run on Angkor (27 December 2026): its words, cuts and script as recorded; every model
answer here is a stub."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import config, fact_evidence, fewer_shots, scene_planner
from src import line_rewording as lw
from src import prevoice_lines as pl
from src.checkpoints import Checkpoints
from src.visual_engine import MissingAssetsError
from tests.test_stab_standin import make_set

CASE = json.loads((Path(__file__).parent / "fixtures" / "rc100_angkor.json").read_text(encoding="utf-8"))
OLD = ("Engineered with an intricate water management network to stabilize, store, and disperse runoff, "
       "Angkor operated as a hydraulic city.")
NEW = ("Below these stone towers, an intricate water management network stabilized, stored and dispersed runoff: "
       "Angkor operated as a hydraulic city.")
BEFORE = "How do colossal stone temples stand on shifting sand? In Cambodia, Angkor preserves Khmer capitals."
AFTER = "By one estimate, it covered at least 380 square miles. This delicate balance prompts an enduring question."
BEAT = "Engineered with an intricate water management network to stabilize,"
PHOTOS = [{"file": "03.jpg", "text": "Carved face"}, {"file": "07.jpg", "text": "Stone towers of the Bayon"}]


def _payload(sentence=OLD, ids=("fact-6",), **more):
    return {"narration_script": f"{BEFORE} {sentence} {AFTER}", "hook_sentence": BEFORE.split("? ")[0] + "?",
            "closing_sentence": "This delicate balance prompts an enduring question.", "origin": "gemini-free",
            "caption": "Angkor.", "guardrail_passed": True, "hook_plan": {"asked": "question"},
            "sentence_trace": [{"sentence": sentence, "fact_ids": list(ids)}], **more}


# ------------------------------------------------------------------ why no shot fewer
def _plan(tmp_path):
    words = [{"word": w, "start": at, "dur": d} for w, at, d in CASE["words"]]
    pool = make_set(tmp_path / "topic", [(f"Photo {i}.jpg", "Shows it.", "yes", True) for i in range(9)],
                    size=(90, 160))
    graphics = [tmp_path / f"graphic_{n}.mp4" for n in ("map", "numbers")]
    [g.write_bytes(b"clip") for g in graphics]
    beats = []
    for start, end in zip(CASE["cuts"], [*CASE["cuts"][1:], CASE["total"]], strict=True):
        said = scene_planner._spoken(words, start, end)
        beats.append({"start": start, "end": end, "text": " ".join(words[i]["word"] for i in said),
                      "word_span": [said[0], said[-1] + 1]})
    scenes = [pool[0], graphics[0], pool[1], pool[2], graphics[1], pool[0], *pool[3:8]]
    return scene_planner._worded(beats, words), scenes, [b["end"] - b["start"] for b in beats], words, pool


def _judge(_beats, scenes, durations):
    return scene_planner.reel_photo_coverage(scenes, durations)


def test_the_log_says_why_the_line_could_not_go_to_the_photos_beside_it(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    beats, scenes, durations, words, _pool = _plan(tmp_path)
    caplog.set_level("INFO", logger="src.fewer_shots")
    assert fewer_shots.recut(beats, scenes, durations, words, set(range(11)) - {5}, _judge, lambda p, x: True) is None
    said = [r.message for r in caplog.records if "cannot go to the photos beside it" in r.message]
    assert len(said) == 1 and said[0].startswith("Beat 6:")
    for why in ("beat 5 is no photo", "beats 6-7: 8.5 s for 1 photo(s), 6.0 s at most",
                "beats 6-8: 13.2 s for 2 photo(s), 12.0 s at most", "no cut on a word leaves each photo"):
        assert why in said[0], said[0]


def test_the_log_names_the_photo_that_was_refused_for_the_words_it_would_take(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    from tests.test_rc98_fewer_shots import judge, plan
    shown = [0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    beats, scenes, durations, words = plan(tmp_path, "toxic_rivers_first_emperor", shown)
    caplog.set_level("INFO", logger="src.fewer_shots")
    assert fewer_shots.recut(beats, scenes, durations, words, set(), judge, lambda p, x: False) is None
    assert "cut into beat 2 for 5.2 s + beat 4 for 6.0 s" in caplog.text and "does not show “210 B.C." in caplog.text
    assert "every other cut: not looked at, 4 were" in caplog.text


# ------------------------------------------------------------------ which line, and which sentence
def test_the_one_line_and_the_photos_the_video_does_not_show(tmp_path):
    beats, scenes, durations, _words, pool = _plan(tmp_path)
    asked = lw.asked_line(_judge(beats, scenes, durations), beats, scenes, [*pool, scenes[1]])
    assert asked == {"beat": 6, "text": BEAT, "unused": [pool[8]]}
    assert lw.asked_line(_judge(beats, scenes, durations), beats, scenes, pool[:8]) is None      # none is left
    two = [*scenes[:9], pool[1], pool[1]]
    assert lw.asked_line(_judge(beats, two, durations), beats, two, pool) is None                # two lines
    assert lw.asked_line({"repeats": [], "long_holds": [{"beats": [4], "seconds": 7}]}, beats, scenes, pool) is None
    assert lw.asked_line({"repeats": [{"beat": 6, "first": 1}], "long_holds": [{"beats": [8, 9], "seconds": 9}]}, beats,
                         scenes, pool) is None                                                   # another problem too


def test_the_sentence_of_a_beat_is_the_one_that_says_most_of_it():
    text = _payload()["narration_script"]
    assert lw.sentence_of(text, BEAT) == OLD
    assert lw.sentence_of(text, "a hydraulic city. By one estimate, it covered") == \
        "By one estimate, it covered at least 380 square miles."
    assert lw.sentence_of(text, "words nobody said") == lw.sentence_of(text, "") == ""


@pytest.mark.parametrize("after, why", [
    (_payload(NEW), ""),
    (_payload(NEW, ids=()), "no longer states fact-6"),
    (_payload(NEW.replace("Angkor", "the site")), "lost Angkor"),
    (_payload(NEW + " It rained."), "one sentence in place of one"),
    (_payload(OLD), "one sentence in place of one"),
    (_payload(NEW, origin="curated"), "another script"),
    ({**_payload(NEW), "narration_script": _payload(NEW)["narration_script"].replace("at least 380", "380")},
     "changed another line")])
def test_only_the_same_script_with_that_sentence_and_its_facts_is_taken(after, why):
    new, said = lw.problem(_payload(), after, OLD)
    assert (new == NEW and said == "") if not why else (new == "" and why in said)


# ------------------------------------------------------------------ the run
@pytest.fixture
def world(db, tmp_path, monkeypatch):
    run_dir = tmp_path / "run_01_topic_1"
    run_dir.mkdir()
    coord = main.PipelineCoordinator(db)
    topic = db.get_topic_by_id("01_topic")
    db.create_run(run_dir.name, "01_topic")
    (run_dir / "verified_script.json").write_text(json.dumps(_payload()), encoding="utf-8")
    w = SimpleNamespace(coord=coord, topic=topic, dir=run_dir, asked=[], stages=[], revised=_payload(NEW), photo=2,
                        line={"beat": 6, "text": BEAT, "unused": [tmp_path / "07.jpg"]}, left=1e9)
    monkeypatch.setattr(config, "RUN_DEADLINE_MINUTES", 240)
    monkeypatch.setattr(pl, "enabled", lambda: True)
    monkeypatch.setattr(pl, "pool_descriptions", lambda *a: PHOTOS)
    monkeypatch.setattr(pl, "judge", lambda text, photos, title: [
        {"sentence": s, "kind": "shown" if s == NEW and w.photo else "abstract", "photo": w.photo if s == NEW else None}
        for s in pl.sentences(text)])
    monkeypatch.setattr(fact_evidence, "current_fact_review", lambda p: True)
    monkeypatch.setattr(coord, "_progress_note", lambda *a, **k: None)

    def write(topic, run_id, run_dir, dry_run, initial_payload=None, initial_notes="", keep_opening=False):
        assert keep_opening and initial_payload["narration_script"] == _payload()["narration_script"]
        w.asked.append(initial_notes)
        if isinstance(w.revised, Exception):
            raise w.revised
        return dict(w.revised)
    monkeypatch.setattr(coord, "_write_and_check_script", write)

    def stages(topic, run_id, run_dir, auto, dry, previous, again=False):
        w.stages.append(again)
        if not again or w.fails_again:
            refused = MissingAssetsError("Reel photo coverage: a photo shown again: beat 6 repeats beat 1.")
            refused.line = w.line
            raise refused
        return {"status": "ready"}
    w.fails_again = False
    monkeypatch.setattr(coord, "_run_stages", stages)
    w.run = lambda: coord._produce_and_publish(topic, run_dir.name, run_dir, False, True, "queued")
    w.script = lambda: json.loads((run_dir / "verified_script.json").read_text(encoding="utf-8"))
    w.record = lambda: json.loads((run_dir / lw.RECORD).read_text(encoding="utf-8"))
    return w


def test_the_line_is_said_again_once_and_the_run_goes_on(world):
    assert world.run() == {"status": "ready"} and world.stages == [False, True]
    assert len(world.asked) == 1 and OLD in world.asked[0] and "Stone towers of the Bayon" in world.asked[0]
    kept = world.script()
    assert kept["narration_script"] == _payload(NEW)["narration_script"] and NEW in kept["picture_lines_note"]
    assert kept["hook_plan"] == {"asked": "question"} and world.record()["outcome"] == "taken"
    assert world.record()["photo"] == "07.jpg"
    # the second pass finds it a checked script of this run, whose voice is not the first take's
    checkpoints = Checkpoints(world.dir)
    assert checkpoints.reusable("script", world.coord._script_inputs(world.topic))
    first, second = (world.coord.voice_inputs(_payload(s)["narration_script"], True) for s in (OLD, NEW))
    assert first != second


def test_it_never_loops_in_the_run_or_in_its_resume(world):
    world.fails_again = True
    with pytest.raises(MissingAssetsError):
        world.run()
    assert world.stages == [False, True] and len(world.asked) == 1
    with pytest.raises(MissingAssetsError):
        world.run()                                                  # a resume of it
    assert len(world.asked) == 1 and world.stages == [False, True, False]


@pytest.mark.parametrize("revised, photo, why", [
    (_payload(NEW, ids=()), 2, "no longer states fact-6"), (_payload(NEW), None, "no unused photo shows it"),
    (RuntimeError("Script rejected by guardrail: 2 claims"), 2, "did not pass its checks")])
def test_a_rewording_that_is_not_taken_ends_the_run_with_its_script_as_it_was(world, revised, photo, why):
    world.revised, world.photo = revised, photo
    with pytest.raises(MissingAssetsError, match="beat 6 repeats beat 1"):
        world.run()
    assert world.script() == _payload() and world.stages == [False] and why in world.record()["why"]
    assert world.coord.db.get_run(world.dir.name)["script_payload"]["narration_script"] == \
        _payload()["narration_script"]


@pytest.mark.parametrize("change", ["no line", "protected", "no time", "a person's script", "kept words", "off"])
def test_what_is_never_said_again(world, monkeypatch, change):
    if change == "no line":
        world.line = None
    elif change == "protected":
        world.line["text"] = "This delicate balance prompts an enduring question."
    elif change == "no time":
        monkeypatch.setattr(main.worker_deadline, "production_seconds", lambda run_id: 239 * 60)
    elif change == "a person's script":
        (world.dir / "verified_script.json").write_text(json.dumps(_payload(human_reviewed=True)), encoding="utf-8")
    elif change == "kept words":
        monkeypatch.setattr(world.coord, "_feedback", lambda: {"from_run": "r", "reason": "sound"})
    else:
        monkeypatch.setattr(pl, "enabled", lambda: False)
    with pytest.raises(MissingAssetsError):
        world.run()
    assert world.asked == [] and world.stages == [False] and not (world.dir / lw.RECORD).exists()


def test_the_real_plan_gate_names_the_line(tmp_path, monkeypatch, db):
    """The render loop as it is, offline: no other photo, detail or shot settles beat 4, so the refusal carries it."""
    from src import beat_images
    from tests.test_d16_graphic_repair import _setup
    from tests.test_rc93_filler import photos, timed
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)
    pool = photos(tmp_path / "assets", 5, "Shows the mortar.")
    lines = ["The opening is here.", "It heals very well.", "A bare line stands here.", "Another line follows it now.",
             "It holds quite fast."]
    beats, words = timed(lines, [4.0, 5.9, 5.9, 5.9, 5.9])

    def plan_of(media, _feedback):
        return [pool[0], pool[1], pool[2], pool[0], pool[3]]
    coord, renders, _start = _setup(db, monkeypatch, tmp_path, pool, plan_of, [], real_gate=True)
    monkeypatch.setattr(beat_images, "source_gaps_once", lambda *a, **k: ([], []))
    monkeypatch.setattr(coord, "_fit_pictures", lambda r, t, b, scenes, *a, **k: (list(scenes), {
        "unshown": [{"beat": 4, "line": lines[3], "hold_refused": "refused"}]}))
    monkeypatch.setattr(coord, "_settle_repeats", lambda r, t, b, s, d, f, h, where, *a, **k: (b, s, d, f, h, where))
    monkeypatch.setattr(main, "segment_beats", lambda *a, **k: [dict(b) for b in beats])
    monkeypatch.setattr(main, "plan_scenes", lambda beats_, media, feedback="", **k: (
        plan_of(media, feedback), [b["end"] - b["start"] for b in beats_], "n"))
    db.create_run("r_gate", "01_topic")
    with pytest.raises(MissingAssetsError) as refused:
        coord._render_approve_publish({"id": "01_topic", "title": "The site"}, "r_gate", tmp_path / "run",
                                      {"title": "T", "caption": "Story.", "narration": " ".join(lines)}, list(pool),
                                      pool[0], tmp_path / "v.mp3", tmp_path / "bed.wav", words, beats[-1]["end"], True,
                                      True, None)
    assert renders == [] and refused.value.line == {"beat": 4, "text": lines[3], "unused": [pool[4]]}
