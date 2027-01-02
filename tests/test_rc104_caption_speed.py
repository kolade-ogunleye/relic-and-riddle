"""Time-aware choice among otherwise legal Reel captions. Development #108."""

from src import caption_construct as cc, video_composer as vc


def _opening():
    words = "An earthquake broke this statue, yet visitors heard it sing at dawn.".split()
    frames = [0, 3, 10, 14, 16, 28, 30, 37, 39, 42, 46, 48]
    durations = [2, 6, 3, 1, 11, 1, 6, 1, 1, 3, 1, 5]
    return [{"word": word, "start": start * 0.08, "dur": dur * 0.08}
            for word, start, dur in zip(words, frames, durations, strict=True)]


def test_the_rapid_group_can_be_made_readable_without_changing_any_word_or_time():
    words = _opening()
    before = [dict(w) for w in words]
    phrases = vc.caption_phrases(words)
    times = vc.burst_timings(phrases, first_frame_whole=vc.CAPTION_FIRST_FRAME_WHOLE_S, dwell=True)
    rates = vc.reading_rates(phrases, times)
    assert rates["over_max"] == 0
    assert rates["timing_defects"] == []
    assert [w for phrase in phrases for w in phrase] == before
    assert all(b - a >= vc.CAPTION_SPLIT_MIN_S for a, b, _ in times)


def test_reading_pace_only_changes_reel_preferences_after_existing_constraints():
    words = _opening()
    fast = cc._Run(words, cc.boundary_classes(words), vc.FONT_SIZE)
    slow = cc._Run([dict(w, start=w["start"] * 2, dur=w["dur"] * 2) for w in words],
                   cc.boundary_classes(words), vc.FONT_SIZE)
    a = fast.burst_cost(5, 8, 0, len(words))
    b = slow.burst_cost(5, 8, 0, len(words))
    assert a[:-1] == b[:-1]
    assert a[-1] > b[-1]
