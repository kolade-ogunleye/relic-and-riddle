"""rc85: every cut lands at or before the first word of the line it opens. Production Borobudur run 58 (rc84): the map
beat's line "Rising across Central Java, Indonesia," ends where "the complex aligns ..." begins (7.96 s), but the
map was too short to read at its fastest build, so rc84's fit_graphic_beats moved its cut later onto a word of the
next line (8.72 s, "aligns"): the map stayed under the next line and its caption, and the video check blocked the run.
The word timings are the production run's, timings only (tests/fixtures/rc85_borobudur58_words.json: every start and
duration kept exactly, each word a placeholder of the same length with its punctuation and capitals)."""
import json
from pathlib import Path

import pytest

from src import graphic_timing
from src.scene_planner import MIN_BEAT, fit_graphic_beats, late_cuts, segment_beats

WORDS = json.loads((Path(__file__).parent / "fixtures" / "rc85_borobudur58_words.json").read_text(encoding="utf-8"))
TOTAL = WORDS[-1]["start"] + WORDS[-1]["dur"] + 0.3


def _plan(graphic_beats, tmp_path):
    beats = segment_beats(WORDS, TOTAL)
    # rc92: a route, whose reading is still fitted to its beat; every other graphic is only given a beat that carries it
    scenes = [tmp_path / (f"{k}/graphic_route.mp4" if k in graphic_beats else f"photo_{k}.jpg")
              for k in range(len(beats))]
    return beats, scenes, [b["end"] - b["start"] for b in beats]


def test_the_production_map_beat_keeps_its_cut_at_the_next_line(monkeypatch, tmp_path):
    beats, scenes, durations = _plan({1}, tmp_path)
    # the next line opens on word 16 ("the", 7.96 s); the map's line is words 11 to 15
    assert beats[1]["word_span"] == [11, 16] and beats[2]["word_span"][0] == 16
    assert beats[2]["start"] == pytest.approx(7.96) == WORDS[16]["start"]
    monkeypatch.setattr(graphic_timing, "short_by", lambda clip, seconds: 0.7 if seconds < 2.64 + 0.7 - 1e-6 else 0.0)
    nb, nd, moves = fit_graphic_beats(beats, scenes, durations, WORDS)
    # the line before ends at 5.28 s (word 10: 4.36 + 0.92) and the map's line starts at 5.32 s: no pause either side
    assert [m["cut"] for m in moves] == ["kept"] and moves[0]["short_s"] == pytest.approx(0.7)
    assert sum(nd[:2]) == pytest.approx(7.96)
    assert late_cuts(nb, nd, WORDS) == []


@pytest.mark.parametrize("short", [0.05, 0.3, 0.7, 1.5, 4.0])
def test_no_cut_lands_after_its_line_starts_for_a_graphic_on_any_beat(monkeypatch, tmp_path, short):
    """Every beat of the production narration in turn is a graphic short by `short` seconds."""
    for k in range(len(segment_beats(WORDS, TOTAL))):
        beats, scenes, durations = _plan({k}, tmp_path)
        monkeypatch.setattr(graphic_timing, "short_by",
                            lambda clip, seconds, d=durations[k]: max(0.0, d + short - seconds))
        nb, nd, moves = fit_graphic_beats(beats, scenes, durations, WORDS)
        assert late_cuts(nb, nd, WORDS) == [], (k, moves)
        assert sum(nd) == pytest.approx(sum(durations))
        assert all(d >= MIN_BEAT - 1e-6 for j, d in enumerate(nd) if j != k and durations[j] >= MIN_BEAT)
        assert [b["text"] for b in nb] == [b["text"] for b in beats]   # every line stays with its picture


def test_late_cuts_names_a_cut_after_its_line_starts():
    beats = segment_beats(WORDS, TOTAL)
    durations = [b["end"] - b["start"] for b in beats]
    assert late_cuts(beats, durations, WORDS) == []
    moved = list(durations)
    moved[1] += 0.76          # the rc84 move: the map's cut onto "aligns" (8.72 s)
    moved[2] -= 0.76
    assert late_cuts(beats, moved, WORDS) == [{"beat": 3, "cut": 8.72, "first_word": 7.96, "late_s": 0.76}]
    # half a frame of rounding is tolerated when asked
    nudged = list(durations)
    nudged[1] += 0.01
    nudged[2] -= 0.01
    assert late_cuts(beats, nudged, WORDS, tolerance=0.5 / 30) == []
    assert late_cuts(beats, nudged, WORDS) != []
