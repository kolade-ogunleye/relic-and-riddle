"""Stand-ins that several test files share, so a new argument of the real function is taken in one place."""


def fixed_beats(monkeypatch, beats) -> None:
    """main.segment_beats gives these beats, new ones at each call, whatever it is asked with."""
    import main
    monkeypatch.setattr(main, "segment_beats", lambda *args, **kwargs: [dict(beat) for beat in beats])


def recorded_lines(folder, lines, words=None):
    """Give a stand-in recording its actual sentences and, where the cuts carry spans, the recorded words."""
    import json
    from src.prevoice_lines import RECORD_FILE

    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"sentence": line, "kind": "shown", "visual": "named_subject"} for line in lines]
    (folder / RECORD_FILE).write_text(json.dumps({"verdicts": rows}), encoding="utf-8")
    if words is not None:
        (folder / "words.json").write_text(json.dumps(words), encoding="utf-8")


def checked_photos(monkeypatch, folder, lines, words=None):
    """Stub the external picture model only. Let the render loop build and verify the proof itself."""
    from src import beat_images, config

    recorded_lines(folder, lines, words)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", folder / "test_picture_cache.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", lambda *args, **kwargs: {
        "checked": True, "shows": True, "burned_in_text": False, "intruder": "none",
        "line": "fits", "reason": "fixture photo"})
