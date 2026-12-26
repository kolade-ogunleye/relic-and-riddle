"""rc97 S1: a genuine question is a mystery, whatever verb follows its question word. Production, 2026-12-26: three
drafts opening on a question ("How was an unknown ...") were refused as labels and the run was lost."""
import pytest

from src.script_engine import HOOK_PROBLEM, blocking_problems, hook_problems, is_question

QUESTIONS = [
    f"{word} {verb} {rest}?"
    for word, rest in (("How", "found inside the monument"), ("Where", "hiding all this time"),
                       ("Why", "never opened"), ("When", "lost to the sea"), ("Who", "behind the wall"),
                       ("What", "under the floor"))
    for verb in ("was a sealed room", "is the oldest door", "were the missing stones", "are one people")
] + ["Is there a room behind the wall?", "Can a stone sing?", "Did the wall fall?", "Was the king a prisoner?",
     "Didn't anyone hear the ship?", "“Why was the door sealed?”"]
LABELS = [
    "This tower was a prison.", "The Stone Tower is a prison.", "Trepanation is the oldest surgery.",
    "These tunnels were dug by miners.", "Meet the oldest machine.",
    # they end on a question mark but ask nothing, or label before they ask
    "Did you know the tomb is empty?", "Have you ever wondered how it stood?", "What if I told you it moved?",
    "This tower was a prison, wasn't it?", "The Stone Tower is a prison, right?",
    # a question word that opens a statement
    "What was a quarry is now a lake.",
]


@pytest.mark.parametrize("text", QUESTIONS)
def test_a_question_is_never_a_label(text):
    assert is_question(text)
    assert hook_problems(text + " It was dug by hand.") == []


@pytest.mark.parametrize("text", LABELS)
def test_a_statement_that_labels_still_blocks(text):
    problems = hook_problems(text + " It was dug by hand.")
    assert any(p.startswith(HOOK_PROBLEM + "the first sentence opens on a label") for p in blocking_problems(problems))


@pytest.mark.parametrize("text", ["Inside was a sealed room.", "Nobody was the first to climb it."])
def test_a_capital_that_only_starts_the_sentence_is_not_a_name(text):
    assert blocking_problems(hook_problems(text)) == []


def test_a_long_question_keeps_the_word_cap():
    text = "How was the one unknown sealed room that nobody ever opened found inside the monument?"
    assert [p for p in blocking_problems(hook_problems(text)) if "-word sentence" in p]
