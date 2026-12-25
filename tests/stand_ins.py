"""Stand-ins that several test files share, so a new argument of the real function is taken in one place."""


def fixed_beats(monkeypatch, beats) -> None:
    """main.segment_beats gives these beats, new ones at each call, whatever it is asked with."""
    import main
    monkeypatch.setattr(main, "segment_beats", lambda *args, **kwargs: [dict(beat) for beat in beats])
