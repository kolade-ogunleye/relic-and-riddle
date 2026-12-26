"""rc96: what a page is asked for comes from the whole page, not from its first sentences (production, the Sphinx's
nose, 26 December 2026: neither witness of the topic's own points reached the research)."""
from src import free_evidence as fe

TOPIC = {"id": "t", "title": "The Tower's Bell: Who Took It?", "hook": "Who took the bell, if it was gone before 1798?",
         "key_facts": ["Norden's book of 1755 already shows the tower without its bell.",
                       "The historian al-Maqrizi blamed one man."], "location": {}}
FILLER = [f"The tower has {n} steps and stands in the old town." for n in range(200, 300)]
WITNESS = ["Drawings by Frederic Norden in 1737 show the bell missing.",
           "The historian al-Maqrīzī wrote that one man took the bell."]


def _numbers(sentence):
    """What quotes_for takes: a sentence with a figure or a word of the subject."""
    return any(c.isdigit() for c in sentence) or "tower" in sentence or "bell" in sentence


def test_what_the_topic_asks_is_found_at_the_end_of_a_long_page():
    asked = fe._asked(TOPIC, ["tower"])
    page = [*FILLER, *WITNESS]
    chosen = fe.choose(page, _numbers, asked, 45)
    assert len(chosen) == 45 and all(w in chosen for w in WITNESS)
    assert [page.index(s) for s in chosen] == sorted(page.index(s) for s in chosen)   # the page's own order
    assert chosen[:20] == FILLER[:20]                                                  # and its beginning, as before


def test_at_most_half_goes_to_what_is_asked():
    page = [f"The bell was taken by man {n}, wrote the historian Norden." for n in range(500, 600)] + FILLER
    chosen = fe.choose([*FILLER[:60], *page], _numbers, fe._asked(TOPIC, ["tower"]), 10)
    assert sum("Norden" in s for s in chosen) == 5 and chosen[:5] == FILLER[:5]


def test_a_topic_that_asks_nothing_reads_from_the_top_as_before():
    assert fe.choose(FILLER, _numbers, set(), 12) == FILLER[:12]
    assert fe.choose(["No figure here."], _numbers, set(), 12) == []


def test_the_subjects_own_words_are_not_what_is_asked():
    asked = fe._asked(TOPIC, ["tower", "bell tower"])
    assert "tower" not in asked and "bell" not in asked and {"norden", "maqriz", "1755", "histor"} <= asked


def test_one_shared_word_is_no_reason():
    page = [*FILLER, "Another book lists the prices."]
    assert "Another book lists the prices." not in fe.choose(page, _numbers, fe._asked(TOPIC, ["tower"]), 20)


def test_a_line_about_something_else_is_never_asked_for():
    """Review: a cited guide's sentence about a chapel shared two words with the topic's points and became a fact."""
    guide = ["The tower stands near the car park.", "Its book of prices was blamed by the historian of the chapel."]
    assert fe.choose(guide, _numbers, fe._asked(TOPIC, ["tower"]), 8) == guide[:1]


def test_everyday_words_ask_for_nothing():
    asked = fe._asked({"title": "More than people have said", "key_facts": ["It was only made after some years."]}, [])
    assert asked == set()


def test_a_myth_brings_its_answer_along():
    myth = "Norden blamed the bell's loss on a cannon."
    page = [*FILLER, myth, "This story is false.", "The tower has a gate."]
    chosen = fe.choose(page, _numbers, fe._asked(TOPIC, ["tower"]), 20)
    assert chosen[-2:] == [myth, "This story is false."]
