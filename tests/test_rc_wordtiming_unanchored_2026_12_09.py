"""rc-wordtiming follow-up (2026-12-09, run #57): Azure reports the word before a <break> with offset -1 and the rest
of the script as its text; such a boundary is clipped at the next boundary's word. A dash compound the voice times as
two words is joined back into the script's one word."""
import json
from pathlib import Path

import pytest

from src.audio_engine import WordTimingError, align_words_with_script, clip_boundaries

FIXTURE = Path(__file__).parent / "fixtures" / "rc_wordtiming" / "run57_azure_boundaries.json"


def _run57():
    fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
    boundaries = [(text, start, 0.3, off, length) for text, start, off, length in fx["boundaries"]]
    return fx["script"], fx["ssml"], boundaries


def test_the_real_azure_take_of_run_57_maps_one_to_one():
    script, ssml, boundaries = _run57()
    assert sum(1 for b in boundaries if b[3] < 0) == 2          # the two runaway boundaries are in the capture
    words = sorted(clip_boundaries(ssml, boundaries), key=lambda w: w["start"])
    out = align_words_with_script(script, words)
    assert len(out) == len(script.split())
    assert [w["word"] for w in out] == script.split()
    assert all(b["start"] >= a["start"] for a, b in zip(out, out[1:], strict=False))


def test_an_unanchored_boundary_keeps_only_its_own_word():
    ssml = "<speak>approximately <break time='300ms'/> 280 feet</speak>"
    words = clip_boundaries(ssml, [("approximately 280 feet", 1.0, 0.5, -1, 99), ("280", 1.8, 0.4, 999, 3),
                                   ("feet", 2.3, 0.3, 999, 4)])
    assert [w["word"] for w in words] == ["approximately", "280", "feet"]


def test_an_unanchored_boundary_without_the_next_word_is_left_whole():
    words = clip_boundaries("<speak>In 1963 a wall</speak>", [("In 1963", 0.0, 0.6, -1, 0), ("a", 0.7, 0.1, -1, 0)])
    assert [w["word"] for w in words] == ["In", "1963", "a"]


@pytest.mark.parametrize("parts", [["Arab", "Byzantine"], ["Arab", "–", "Byzantine"]])
def test_a_dash_compound_timed_as_two_words_is_one_script_word(parts):
    timed = [{"word": "During", "start": 0.0, "dur": 0.3}, {"word": "the", "start": 0.3, "dur": 0.1}]
    t = 0.5
    for p in parts:
        timed.append({"word": p, "start": t, "dur": 0.3})
        t += 0.35
    timed.append({"word": "wars,", "start": t, "dur": 0.4})
    out = align_words_with_script("During the Arab–Byzantine wars,", timed)
    assert [w["word"] for w in out] == ["During", "the", "Arab–Byzantine", "wars,"]
    assert out[2]["start"] == 0.5 and out[2]["dur"] == pytest.approx(t - 0.35 + 0.3 - 0.5)


def test_words_that_are_script_words_on_their_own_are_not_joined():
    timed = [{"word": w, "start": i * 0.4, "dur": 0.3} for i, w in enumerate(["a", "rab", "Byzantine", "wars"])]
    with pytest.raises(WordTimingError):
        align_words_with_script("a Arab–Byzantine wars", timed)


def test_a_word_timed_twice_still_fails():
    timed = [{"word": w, "start": i * 0.4, "dur": 0.3} for i, w in enumerate(["the", "wars", "wars", "ended"])]
    with pytest.raises(WordTimingError):
        align_words_with_script("the wars ended", timed)


def _timed(words):
    return [{"word": w, "start": i * 0.4, "dur": 0.3} for i, w in enumerate(words)]


@pytest.mark.parametrize("script,words", [
    ("the Arab–Byzantine okay wars", ["the", "Arab", "Byzantine", "OK", "wars"]),
    ("Saint Arab–Byzantine wars", ["St", "Arab", "Byzantine", "wars"]),
])
def test_a_compound_and_a_word_said_another_way_in_one_take(script, words):
    """Review of cc5d6faa, finding 1: one take with both used to be refused."""
    out = align_words_with_script(script, _timed(words))
    assert [w["word"] for w in out] == script.split()


def test_a_word_timed_twice_after_a_compound_is_named_where_it_is():
    """Review finding 2: the error named the compound, not the doubled word."""
    with pytest.raises(WordTimingError, match="ended"):
        align_words_with_script("the Arab–Byzantine wars ended in peace",
                                _timed(["the", "Arab", "Byzantine", "wars", "ended", "ended", "in", "peace"]))


def test_a_punctuation_boundary_next_does_not_stop_the_clip():
    """Review finding 4: the clip reads the next boundary that has a word."""
    words = clip_boundaries("<speak>x</speak>", [("approximately 280 feet", 1.0, 0.5, -1, 99), ("—", 1.5, 0.1, -1, 0),
                                                 ("280", 1.8, 0.4, -1, 0), ("feet", 2.3, 0.3, -1, 0)])
    assert [w["word"] for w in words if w["word"] != "—"] == ["approximately", "280", "feet"]


def test_an_unanchored_boundary_is_clipped_before_an_anchored_one():
    ssml = "<speak>approximately <break time='300ms'/> 280 feet</speak>"
    at = ssml.index("280")
    words = clip_boundaries(ssml, [("approximately 280 feet", 1.0, 0.5, -1, 99), ("280", 1.8, 0.4, at, 3),
                                   ("feet", 2.3, 0.3, ssml.index("feet"), 4)])
    assert [w["word"] for w in words] == ["approximately", "280", "feet"]
