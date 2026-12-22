"""rc88 (script.caption_break, 5 times in 4 production runs): captions forced to end on a word that cannot end one.

The breaker's search is exhaustive (caption_construct: one dynamic programme over every burst of a sentence), so a
kept closed-word end means no construction ends that caption on a phrase boundary. On the three production sentences
whose words are known, the phrase the captions must show whole fits neither one line nor two rows at the smallest size
(two of them by 2-3 px of a 640 px line). The finding now names that phrase and how far over it is, so the one
narrow edit (and a rewrite's feedback) is told which words to shorten; the shortened wording clears the lint."""
import pytest

from src import improve
from src.script_engine import CAPTION_BREAK_PROBLEM, blocking_problems, caption_break_findings, caption_break_problems

RAPA_NUI = "Across those centuries, Rapa Nui society erected enormous stone figures."
AMBER = ("Inside Catherine Palace near Saint Petersburg, Russia, museum staff tried hiding the fragile amber panels "
         "behind wallpaper.")
RICHAT = "The rings formed from rock layers that cooled between 94 and 100 million years ago."


@pytest.mark.parametrize("sentence, shown, phrase, over", [
    (RAPA_NUI, "Across those |", "Across those centuries,", 1),
    (AMBER, "Inside Catherine Palace near |", "Inside Catherine Palace", 1),
    (RICHAT, "that cooled between 94 and |", "between 94 and 100 million years ago.", 14),
])
def test_the_finding_names_the_phrase_no_caption_can_hold(sentence, shown, phrase, over):
    found = [f for f in caption_break_findings(sentence) if f["kind"] == "burst"]
    assert [f["shown"] for f in found] == [shown]
    assert found[0]["unset"] == [{"phrase": phrase, "letters_over": over}]
    problems = caption_break_problems(sentence)
    assert len(problems) == 1 and problems[0].startswith(CAPTION_BREAK_PROBLEM)
    assert f"“{phrase}” (about {over} letter" in problems[0]
    assert "Use shorter common words in that phrase" in problems[0]
    assert "keeping every fact, figure, name and hedge" in problems[0]        # the QF-150 guards are still asked
    assert blocking_problems(problems) == [] and improve.classify(problems[0]) == "script.caption_break"


@pytest.mark.parametrize("edited", [
    "Over those centuries, Rapa Nui society erected enormous stone figures.",
    "In Catherine Palace near Saint Petersburg, Russia, museum staff tried hiding the fragile amber panels behind "
    "wallpaper.",
])
def test_the_shorter_words_the_finding_asks_for_clear_it(edited):
    assert caption_break_findings(edited) == [] and caption_break_problems(edited) == []
