"""rc98: a run refused for a picture goes on with the script and the voice it has.

Recorded (dev, The Island of California, 26 December 2026): the script stage built the topic's first fact sheet at
17:12, but its record was made from the state before that; the resume at 17:49 found another sheet than the record
named, wrote a new script and paid for a second voice. No model, no network."""
import json
from types import SimpleNamespace

import pytest

import main
from src import config
from src.checkpoints import Checkpoints, topic_inputs

SCRIPT = "In 1963 a house wall gave way. Behind it lay a city cut into the rock, eighteen floors deep."


class Stop(Exception):
    """The picture failure after the voice."""


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    for name in ("OUTPUT_DIR", "ASSETS_DIR", "DATA_DIR"):
        monkeypatch.setattr(config, name, tmp_path / name)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path / "OUTPUT_DIR")
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path / "ASSETS_DIR")
    coord = main.PipelineCoordinator(db)
    coord.visual_engine = SimpleNamespace(get_scene_sequence=lambda t: [], hero_image=lambda m, **_: None,
                                          assets_dir=tmp_path / "ASSETS_DIR")
    for name, value in (("_collect_findings", None), ("_upright_photos", set()), ("_screen_photos", None),
                        ("_speech_speed", 1.0), ("_photo_pool_gate", None), ("_script_from_library", None)):
        monkeypatch.setattr(coord, name, lambda *a, value=value, **k: value)
    monkeypatch.setattr(coord, "_lines_against_pictures", lambda t, r, d, dry, payload, *a, **k: payload)
    monkeypatch.setattr(coord, "_prepare_images", lambda *a, **k: ([], None, []))
    monkeypatch.setattr(main.beat_images, "without_burned_in_text", lambda media, *a, **k: media)
    monkeypatch.setattr("src.image_review.strong_stems", lambda folder: set())
    monkeypatch.setattr("src.fact_evidence.current_fact_review", lambda payload: bool(payload.get("reviewed")))
    monkeypatch.setattr(coord, "_verify_final_copy", lambda payload, topic: payload.update(reviewed=True))
    made = {"scripts": 0, "voices": 0, "renders": 0}
    sheet = config.DATA_DIR / "fact_sheets" / "01_topic.json"
    built = tmp_path / "host" / "01_topic.json"

    def write(*_a, **_k):
        made["scripts"] += 1
        if not built.exists():      # the writer's own research, kept beside the shipped place
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_text('{"facts": ["a"]}', encoding="utf-8")
        return {"title": "T", "topic_id": "01_topic", "narration_script": SCRIPT, "caption": "c",
                "guardrail_passed": True, "reviewed": True}
    monkeypatch.setattr(coord, "_write_and_check_script", write)
    monkeypatch.setattr(main, "fact_sheet_path", lambda tid: built if built.exists() else sheet)

    def voice(_text, path, **_k):
        made["voices"] += 1
        path.write_bytes(b"take")
        return [{"word": w, "start": i * 0.4, "dur": 0.3} for i, w in enumerate(SCRIPT.split())]
    eng = coord.audio_engine
    monkeypatch.setattr(eng, "generate_narration", voice)
    monkeypatch.setattr(eng, "get_duration", lambda path: 46.0)
    monkeypatch.setattr(eng, "preferred_provider", lambda *a, **k: "edge")
    monkeypatch.setattr("src.audio_engine.calibrate_pace", lambda *a, **k: None)
    monkeypatch.setattr("src.audio_provenance.record_voice", lambda *a, **k: None)
    eng.last_provider, eng.last_licensed = "edge", False

    def bed(*_a, **_k):
        made["renders"] += 1
        raise Stop("Reel photo coverage: a photo shown again")
    monkeypatch.setattr(coord, "_produce_bed_and_render", bed)
    db.create_run("r1", "01_topic")
    run = config.OUTPUT_DIR / "r1"
    run.mkdir(parents=True)

    def again():
        if not made["renders"]:
            with pytest.raises(Stop):
                coord._produce_and_publish(db.get_topic_by_id("01_topic"), "r1", run, True, True, "queued")
            db.update_run("r1", "failed", error="MissingAssetsError: Reel photo coverage")
        else:
            with pytest.raises(Stop):
                coord.resume_run("r1", dry_run=True)
        return dict(made)
    return SimpleNamespace(coord=coord, made=made, again=again, run=run, sheet=sheet, built=built)


def test_a_topic_s_first_run_refused_for_a_picture_keeps_its_script_and_voice(world, monkeypatch):
    monkeypatch.setattr(world.coord, "_spoken_length_now", lambda saved: "")
    assert world.again() == {"scripts": 1, "voices": 1, "renders": 1}
    assert world.again() == {"scripts": 1, "voices": 1, "renders": 2}     # was: two scripts, two voices
    world.built.write_text('{"facts": ["b"]}', encoding="utf-8")          # other research: written again, as before
    assert world.again()["scripts"] == 2


def test_a_run_from_before_goes_on_too_where_its_fact_review_is_current(world, monkeypatch):
    monkeypatch.setattr(world.coord, "_spoken_length_now", lambda saved: "")
    world.again()
    saved = world.run / "verified_script.json"
    topic = world.coord.topic_engine.get_topic_by_id("01_topic")
    old = {"topic": topic_inputs(topic), "engine": config.SCRIPT_ENGINE, "fact_sheet": {str(world.sheet.resolve()): ""}}
    Checkpoints(world.run).complete("script", old, [saved])
    assert world.again() == {"scripts": 1, "voices": 1, "renders": 2}
    saved.write_text(json.dumps({**json.loads(saved.read_text(encoding="utf-8")), "reviewed": False}), encoding="utf-8")
    Checkpoints(world.run).complete("script", old, [saved])
    assert world.again()["scripts"] == 2                                   # its review is not of this research


def test_a_corrected_sheet_beside_a_shipped_one_is_other_research(world, monkeypatch):
    """The review signs the sheet it names; this host's newer one is another file, and the script is written on it."""
    from src.checkpoints import file_inputs
    monkeypatch.setattr(world.coord, "_spoken_length_now", lambda saved: "")
    world.sheet.parent.mkdir(parents=True, exist_ok=True)
    world.sheet.write_text('{"facts": ["wrong"]}', encoding="utf-8")
    world.again()
    topic = world.coord.topic_engine.get_topic_by_id("01_topic")
    old = {"topic": topic_inputs(topic), "engine": config.SCRIPT_ENGINE, "fact_sheet": file_inputs([world.sheet])}
    Checkpoints(world.run).complete("script", old, [world.run / "verified_script.json"])
    world.built.write_text('{"facts": ["right"]}', encoding="utf-8")       # built since, and the one in use
    assert world.again()["scripts"] == 2


def test_a_take_that_fits_is_not_thrown_away_for_a_measurement(world, monkeypatch):
    """The narrator's pace is measured anew after every take; the take itself says how long the script runs."""
    monkeypatch.setattr(world.coord, "_spoken_length_now", lambda saved: "Narration runs 53.7s (limit 51.5s)")
    world.again()
    assert world.again() == {"scripts": 1, "voices": 1, "renders": 2}
    (world.run / "voiceover.wav").unlink()
    assert world.again()["scripts"] == 2                                   # without a take the measurement counts
