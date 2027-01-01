"""Picture cuts must preserve the reading time that the speech allows on a Reel."""

import pytest

from src import release, video_composer as vc


def _pair(span):
    start = 0.50
    first = [{"word": "ROMAN", "start": start, "dur": 0.3},
             {"word": "CONCRETE", "start": 0.85, "dur": 0.45},
             {"word": "HEALS", "start": 1.35, "dur": 0.3},
             {"word": "ITSELF", "start": 1.70, "dur": 0.3}]
    second = [{"word": "WITH", "start": start + span, "dur": 0.2},
              {"word": "LIME", "start": start + span + 0.25, "dur": 0.3},
              {"word": "CLASTS.", "start": start + span + 0.60, "dur": 0.6}]
    return [first, second]


@pytest.mark.parametrize("span", [1.60, 1.54])
def test_picture_cut_cannot_push_a_line_past_the_cap_or_make_a_fast_line_faster(span):
    phrases = _pair(span)
    plain = vc.burst_timings(phrases, dwell=True)
    moved = vc.snap_to_cuts(phrases, plain, [plain[0][1] - 1 / 30])
    assert moved[0][1] == moved[1][0]
    assert moved[0][1] - moved[0][0] >= min(span, vc.cps_need(phrases[0])) - 1e-9


def test_shortening_a_readable_line_with_room_left_is_still_allowed():
    phrases = _pair(1.8)
    plain = vc.burst_timings(phrases, dwell=True)
    cut = plain[0][1] - 1 / 30
    moved = vc.snap_to_cuts(phrases, plain, [cut])
    assert moved[0][1] == moved[1][0] == cut


def test_cut_that_enlarges_a_fast_window_is_kept():
    phrases = _pair(1.55)
    plain = vc.burst_timings(phrases, dwell=True)
    cut = plain[0][1] + 2 / 30
    moved = vc.snap_to_cuts(phrases, plain, [cut])
    assert moved[0][1] == moved[1][0] == cut
    assert vc.reading_rates(phrases, moved)["over_max"] == 0


def _record(shown_cps, spoken_cps):
    # A single burst at the opening may lose some of its normal lead at frame zero.
    phrase = [{"word": "ARCHAEOLOGISTS", "start": 0.0, "dur": 0.5},
              {"word": "FOUND", "start": 0.55, "dur": 20 / spoken_cps - 0.55}]
    return vc.reading_rates([phrase], [(0.0, 20 / shown_cps, [0.0, 0.55])])


def test_threshold_is_checked_before_rounding_for_display():
    r = _record(17.012, 16.98)
    assert r["over_max"] == r["over_max_held_short"] == 1
    assert r["over_max_pace"] == 0 and not r["timing_defects"]
    assert r["worst"]["shown_cps"] > 17
    assert _record(17.012, 17.01)["over_max_pace"] == 1
    assert _record(17, 17)["over_max"] == 0
    assert _record(20.01, 20.01)["over_20"] == 1


def test_review_does_not_blame_the_voice_for_a_short_display():
    r = _record(17.4, 16.9)
    (check,) = release._reading_rate_checks({"reading_rate": r})
    assert check["status"] == "pass" and check["minor"]
    assert "less time on screen" in check["detail"]
    assert "narration is that fast" not in check["detail"]


def test_review_separates_mixed_causes_and_old_reports():
    r = {**_record(19, 19), "bursts": 4, "over_max": 3, "over_max_pace": 2, "over_max_held_short": 1}
    (mixed,) = release._reading_rate_checks({"reading_rate": r})
    assert "3 of 4" in mixed["detail"] and "less time on screen" in mixed["detail"]
    assert "2 also" in mixed["detail"]
    for key in ("over_max_pace", "over_max_held_short"):
        r.pop(key)
    (old,) = release._reading_rate_checks({"reading_rate": r})
    assert "3 of 4" in old["detail"] and "narration is that fast" not in old["detail"]
