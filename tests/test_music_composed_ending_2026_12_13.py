"""A score's composed ending never leaves the bed without music (2026-12-13).

Every Eleven Music score on disk fades out over its last 5.0-6.6 s and is only ~1 s longer than its bed, so the bed
had no music under the last seconds of narration and in the Reel's loop bridge (the release gate's audio_dropout
blocked 2 of 6 runs). The bed builder now drops an ending it finds by measurement and runs on into the track's
sounding part; a track with no such ending is used exactly as before. Synthetic audio only.
"""
import json
import logging
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from src.audio_engine import AudioEngine
from src.audio_provenance import record_bed

SR = 48000


def _track(path, seconds, levels=(), fade_out=0.0, tone=1.0):
    """A steady stereo chord of `seconds`; `levels` are (from s, to s, dB) passages, and the last `fade_out`
    seconds fall linearly to -70 dB (a composed ending)."""
    t = np.arange(int(seconds * SR)) / SR
    left = sum(np.sin(2 * np.pi * f * tone * t) for f in (110.0, 220.0, 331.0, 523.0))
    right = sum(np.sin(2 * np.pi * f * tone * t + 0.7) for f in (110.0, 221.0, 330.0, 521.0))
    db = np.zeros(len(t))
    for start, end, level in levels:
        db[int(start * SR):int(end * SR)] = level
    if fade_out:
        n = int(fade_out * SR)
        db[-n:] += np.linspace(0.0, -70.0, n)
    sf.write(str(path), np.column_stack((left, right)) * (0.05 * 10 ** (db / 20))[:, None], SR)
    return path


def _bed(tmp_path, name, duration, **kwargs):
    engine = AudioEngine()
    out = engine.generate_ambient_bed(duration, tmp_path / name, sr=SR, **kwargs)
    audio, rate = sf.read(str(out), always_2d=True)
    assert rate == SR and len(audio) == int(SR * duration) and np.all(np.isfinite(audio))
    return engine, audio


def _windows(audio, start, end):
    """The level (dBFS) of each 200 ms of `audio` from `start` to `end` seconds."""
    step = int(0.2 * SR)
    return np.array([10 * np.log10(max(float(np.mean(audio[i:i + step] ** 2)), 1e-12))
                     for i in range(int(start * SR), int(end * SR) - step + 1, step)])


def _as_before(monkeypatch):
    """The bed builder with every track taken as it is: what it did before 2026-12-13."""
    monkeypatch.setattr(AudioEngine, "_past_composed_ending",
                        classmethod(lambda cls, audio, *a, **k: (audio, None)), raising=False)


def test_a_faded_score_is_sounding_to_the_end_of_the_bed(tmp_path):
    """The measured case: a 48 s score whose last 6 s fade out, under a 46 s narration and its 1 s loop bridge."""
    score = _track(tmp_path / "score.wav", 48.0, fade_out=6.0)
    engine, bed = _bed(tmp_path, "bed.wav", 47.05, music_path=score, end_card_at=46.0)
    body = float(np.median(_windows(bed, 5.0, 40.0)))
    tail = _windows(bed, 45.0, 47.0)   # the last second of narration and the bridge (the programme ends at 47.0)
    assert tail.min() > body - 6.0, f"the bed's end is {body - tail.min():.1f} dB under its body"
    # the fade's first half second is still within 6 dB of the body, so the ending is read from 42.5 s
    assert engine.last_music_endings == [{"name": "score.wav", "trimmed_s": 5.5, "ending_from_s": 42.5,
                                          "loop_from_s": 0.0, "loop_needs_s": 12.0}]
    # no click where the track crosses into its loop (39.5-42.5 s): no sample step larger than the music's own
    steps = np.abs(np.diff(bed, axis=0)).max(axis=1)
    assert steps[int(39.4 * SR):int(42.6 * SR)].max() <= steps[int(5 * SR):int(38 * SR)].max() * 1.01


def test_a_track_without_a_composed_ending_is_used_sample_for_sample(tmp_path, monkeypatch):
    """A quiet intro, a quiet passage, and a track that fades out only after the bed has ended: none is an ending
    to drop, and the bed is the one the builder made before."""
    steady = _track(tmp_path / "steady.wav", 48.0, levels=[(0.0, 5.0, -20.0), (20.0, 24.0, -20.0)])
    long_fade = _track(tmp_path / "long.wav", 70.0, fade_out=8.0)
    engines = [_bed(tmp_path, f"new{i}.wav", 47.05, music_path=p, end_card_at=46.0)
               for i, p in enumerate((steady, long_fade))]
    _as_before(monkeypatch)
    for i, p in enumerate((steady, long_fade)):
        _, before = _bed(tmp_path, f"old{i}.wav", 47.05, music_path=p, end_card_at=46.0)
        assert np.array_equal(engines[i][1], before)
        assert engines[i][0].last_music_endings == []


def test_only_the_terminal_fade_is_dropped_not_a_quiet_intro_or_middle(tmp_path):
    score = _track(tmp_path / "score.wav", 48.0, levels=[(0.0, 4.0, -20.0), (20.0, 26.0, -15.0)], fade_out=6.0)
    engine, bed = _bed(tmp_path, "bed.wav", 47.05, music_path=score, end_card_at=46.0)
    body = float(np.median(_windows(bed, 5.0, 40.0)))
    assert _windows(bed, 45.0, 47.0).min() > body - 6.0
    # the quiet passage still plays where the composer put it, and the loop restarts after the quiet intro
    assert np.all(np.abs(_windows(bed, 21.0, 25.0) - (body - 15.0)) < 1.5)
    assert engine.last_music_endings[0]["ending_from_s"] == 42.5
    assert engine.last_music_endings[0]["loop_from_s"] == 4.0


def test_too_little_sounding_music_to_loop_keeps_the_track_and_says_so(tmp_path, monkeypatch, caplog):
    """8 s of music before a 6 s fade is under the four 3 s crossfades the loop needs: the bed is built as before."""
    short = _track(tmp_path / "short.wav", 14.0, fade_out=6.0)
    with caplog.at_level(logging.INFO, logger="src.audio_engine"):
        engine, bed = _bed(tmp_path, "new.wav", 13.0, music_path=short)
    assert any("Music ending kept" in r.getMessage() and "short.wav" in r.getMessage() for r in caplog.records)
    assert engine.last_music_endings[0]["trimmed_s"] == 0.0
    _as_before(monkeypatch)
    assert np.array_equal(bed, _bed(tmp_path, "old.wav", 13.0, music_path=short)[1])


@pytest.mark.parametrize("seconds, level", [(48.0, 0.0), (0.3, 1.0), (48.0, 1e-5)])
def test_silent_very_short_and_near_silent_tracks_still_make_a_bed(tmp_path, seconds, level):
    path = tmp_path / "odd.wav"
    n = int(seconds * SR)
    sf.write(str(path), np.full((n, 2), level) * np.sin(np.arange(n) / 20.0)[:, None], SR)
    engine, _ = _bed(tmp_path, "bed.wav", 10.0, music_path=path)
    assert engine.last_music_endings == []


def test_each_movement_ending_is_dropped_where_its_part_of_the_bed_reaches_it(tmp_path):
    """Two 27 s movements that fade over their last 8 s: each plays 26.5 s of the bed (half, plus the crossfade),
    so the first one's fade would leave a hole before the second comes in, and the second one's at the bed's end."""
    paths = [_track(tmp_path / "one.wav", 27.0, fade_out=8.0),
             _track(tmp_path / "two.wav", 27.0, fade_out=8.0, tone=1.5)]
    engine, bed = _bed(tmp_path, "bed.wav", 47.05, music_paths=paths, end_card_at=46.0)
    body = float(np.median(_windows(bed, 5.0, 15.0)))
    assert _windows(bed, 19.0, 24.0).min() > body - 6.0     # the first movement into the second
    assert _windows(bed, 45.0, 47.0).min() > body - 6.0     # the second to the end
    assert [e["name"] for e in engine.last_music_endings] == ["one.wav", "two.wav"]
    assert all(e["ending_from_s"] == 19.5 and e["trimmed_s"] == 7.5 for e in engine.last_music_endings)


def test_the_bed_record_says_which_endings_were_dropped(tmp_path):
    bed = tmp_path / "ambient_bed.wav"
    bed.write_bytes(b"bed")
    music = {"source": "none", "tracks": []}
    endings = [{"name": "score.mp3", "trimmed_s": 5.5, "ending_from_s": 42.5, "loop_from_s": 0.0,
                "loop_needs_s": 12.0}]
    assert record_bed(bed, music, endings=endings)["music_endings"] == endings
    written = json.loads((tmp_path / "ambient_bed.wav.rights.json").read_text(encoding="utf-8"))
    assert written["music_endings"] == endings
    assert "music_endings" not in record_bed(bed, music, endings=[])


def test_a_failed_measurement_never_fails_the_bed(tmp_path, monkeypatch, caplog):
    """Review round 1: whatever the measurement raises, the bed is the one built before it existed, and it says so."""
    score = _track(tmp_path / "score.wav", 48.0, fade_out=6.0)
    _as_before(monkeypatch)
    _, before = _bed(tmp_path, "old.wav", 47.05, music_path=score, end_card_at=46.0)

    def broken(cls, audio, *a, **k):
        raise MemoryError("the measurement failed")
    monkeypatch.setattr(AudioEngine, "_past_composed_ending", classmethod(broken))
    with caplog.at_level(logging.WARNING, logger="src.audio_engine"):
        engine, bed = _bed(tmp_path, "new.wav", 47.05, music_path=score, end_card_at=46.0)
    assert np.array_equal(bed, before)
    assert engine.last_music_endings == []
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("score.wav" in m and "MemoryError" in m for m in warned), warned


def _trimmed(record_path):
    """The seconds dropped from each source, as the bed's rights record at `record_path` keeps them."""
    return [e["trimmed_s"] for e in json.loads(record_path.read_text(encoding="utf-8")).get("music_endings", [])]


WORDS = [{"word": f"word{i}.", "start": i * 0.5, "dur": 0.4} for i in range(40)]   # a 20 s narration


def _selection(tmp_path):
    """A music selection as music_for returns it: one 22 s score whose last 6 s fade out (16.5 s sounding)."""
    score = _track(tmp_path / "score.wav", 22.0, fade_out=6.0)
    return {"path": score, "paths": [score], "source": "library", "mood": "epic", "credit": "", "tracks": []}


def test_a_reel_records_the_dropped_ending_for_its_first_bed_and_for_a_remix(tmp_path, monkeypatch):
    """The Reel's two bed builds (the first one, and the re-mix when the picture's cuts change) both reach the
    record through main.py: the real engine and the real record_bed, a faded score."""
    import main
    from src import music as music_mod
    from src import sound_plan
    from src.scene_planner import segment_beats

    chosen = _selection(tmp_path)
    monkeypatch.setattr(music_mod, "load_library", list)
    monkeypatch.setattr(main, "music_for", lambda *a, **k: chosen)
    monkeypatch.setattr(sound_plan, "plan_and_mood", lambda words, title="": (None, {"mood": "epic"}))
    record = tmp_path / "ambient_bed.wav.rights.json"
    seen = []

    def render(*args):
        seen.append(_trimmed(record))                      # the first bed's record
        record.unlink()
        durations = [b["end"] - b["start"] for b in segment_beats(WORDS, 20.0)]
        args[-1]([sum(durations[:2]), *durations[2:]])     # bed_for_cuts: a picture hold removes a cut
        seen.append(_trimmed(record))                      # the re-mixed bed's record
        return "rendered"

    coord = object.__new__(main.PipelineCoordinator)
    coord._check_cancel = lambda run_id: None
    coord._seed_bed_from_previous = lambda *a: None
    coord._feedback = dict
    coord._previous_tracks = lambda fb: []
    coord._previous_music = lambda fb: None
    coord._render_approve_publish = render
    coord.audio_engine = AudioEngine()
    coord.audio_engine.voice_quota = lambda: None
    coord.db = SimpleNamespace(record_music_selection=lambda run_id, rows: None, music_published_uses=dict)
    checkpoints = SimpleNamespace(reusable=lambda *a: False, complete=lambda *a: None)
    result = coord._produce_bed_and_render(
        {"id": "fixture", "title": "Fixture"}, "fixture", tmp_path, {"caption": "fixture"}, [], None,
        tmp_path / "voice.wav", tmp_path / "words.json", 20.0, WORDS,
        checkpoints, lambda paths: {}, False, True, None, None)
    assert result == "rendered"
    assert seen == [[5.5], [5.5]]


def test_the_opening_bed_records_the_dropped_ending(tmp_path):
    from src import card_composition
    out = card_composition.mix_opening_bed(AudioEngine(), _selection(tmp_path), tmp_path / "bed.wav", WORDS, None,
                                           21.05, 20.0, [11.4, 10.0], 1.4, sample_rate=SR, loop_seamless=False,
                                           end_card=True)
    assert _trimmed(out.with_suffix(".wav.rights.json")) == [5.5]


def test_a_documentary_records_the_dropped_ending(db, tmp_path, monkeypatch):
    """The 16:9 path's own bed build in produce_deep_dive, stopped once the bed is made."""
    import main
    from src import audio_provenance, sound_plan
    from src.audio_engine import rights_file
    from src.models import DeepDivePackage

    class Stop(Exception):
        pass

    def voice(text, path, **k):
        path.write_bytes(b"voice")
        return WORDS
    chosen = _selection(tmp_path)
    monkeypatch.setattr("src.config.VIDEO_FORMATS", ["reel", "documentary"])
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "music_for", lambda *a, **k: chosen)
    monkeypatch.setattr(sound_plan, "plan_and_mood", lambda words, title="": (None, {"mood": "epic"}))
    monkeypatch.setattr(audio_provenance, "record_voice", lambda path, *a, **k: rights_file(path).write_text("{}"))
    monkeypatch.setattr(main, "documentary_cover", lambda title, **k: {"title": title})
    monkeypatch.setattr(main, "ensure_all", lambda media: (_ for _ in ()).throw(Stop()))   # stop after the bed
    act = {"act_number": 1, "act_title": "A", "target_duration_sec": 40, "visual_intent": "v",
           "narration_text": " ".join(w["word"] for w in WORDS)}
    pkg = DeepDivePackage(topic_id="01_topic", title="T", youtube_title="T", description="d", tags=[], acts=[act],
                          closing_debate_question="q", sources=[])
    coord = object.__new__(main.PipelineCoordinator)
    coord.db, coord.telegram_bot = db, None
    coord.visual_engine = SimpleNamespace(get_scene_sequence=lambda t: [], hero_image=lambda m, **_: None)
    from src.documentary_length import plan as length_plan   # doc-S2: a topic that supplies a documentary
    coord.script_engine = SimpleNamespace(documentary_length=lambda t, **k: length_plan(54, None),
                                          generate_deep_dive=lambda t, feedback="": pkg,
                                          verify_deep_dive_act_by_act=lambda p, t: (True, []))
    engine = coord.audio_engine = AudioEngine()
    engine.generate_narration, engine.get_duration, engine.voice_quota = voice, lambda p: 20.0, lambda: None
    engine.last_provider, engine.last_licensed = "edge-tts", False
    coord._screen_photos = lambda topic: None
    coord._collect_findings = lambda *a, **k: None
    coord._alert = lambda *a, **k: None
    coord.voice_inputs = lambda text, dry_run: {"licensed_only": False, "allow_paid": False}
    coord._check_cancel = lambda run_id: None
    coord.produce_deep_dive({"id": "01_topic", "title": "Topic 1"}, dry_run=True, run_id="run_doc")
    assert _trimmed(tmp_path / "run_doc" / "ambient_bed.wav.rights.json") == [5.5]
