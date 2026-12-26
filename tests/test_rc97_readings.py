"""rc97: a sentence is held to a disputed reading only when it states it.

Production, 2026-12-26: two edits of a caption said what an undisputed fact of the sheet says (where the people who
lived at a site came from) and were refused as stating the years they lived there, and what the site was for: the
topic's own name and "people lived" had paired them with those facts. The topic here is made up."""
import pytest

from src import fact_sheet, trace_check

FACTS = {
    "f1": "Tarn Hallow is a hill town at 2,430 metres above the sea.",
    "f2": "The town was built without mortar, metal tools or the wheel.",
    "f3": "Radiocarbon dating shows that people lived at Tarn Hallow from around 1420 to 1530.",
    "f4": "Court chronicles indicate that the town was built around 1450.",
    "f5": "Tarn Hallow served as a seasonal royal retreat for King Oswin rather than for permanent inhabitants.",
    "f6": "Edgar Bright believed that Tarn Hallow was a convent for chosen women.",
    "f7": "Edgar Bright also believed the ruins were the birthplace of the dynasty.",
    "f8": "Skeletal evidence reveals that the permanent inhabitants of the sanctuary were diverse immigrants, "
          "including many from coastal regions.",
}


def sheet(facts=None, conflicts=None, topic="tarn_hallow_purpose"):
    rows = [{"id": i, "statement": s, "kind": "other", "disputed": False, "hedge": "", "evidence": []}
            for i, s in (facts or FACTS).items()]
    return {"topic_id": topic, "facts": fact_sheet.mark_conflicts(
        rows, conflicts or {"f3": ["f4"], "f5": ["f6", "f7"], "f6": ["f7"]})}


def refused(sentence, held=None):
    return trace_check.disputed_readings([("caption", sentence)], held or sheet())


@pytest.mark.parametrize("sentence", [
    "The bones hold a surprise: many of the people who lived permanently at Tarn Hallow came from the coast.",
    "Skeletal evidence reveals that many permanent inhabitants of Tarn Hallow were immigrants from coastal regions.",
    FACTS["f8"],
    "The people who lived at Tarn Hallow drank from stone fountains.",      # everyday words and the name
    "Edgar Bright brought Tarn Hallow to the world's attention.",           # who held a reading, not the reading
])
def test_a_sentence_that_states_no_disputed_reading_passes(sentence):
    """Each was refused before rc97."""
    assert refused(sentence) == []


@pytest.mark.parametrize("sentence, reading", [
    ("Tarn Hallow was a royal retreat.", "f5"),
    ("Tarn Hallow was a seasonal retreat for King Oswin.", "f5"),
    ("Tarn Hallow was a convent.", "f6"),
    ("Tarn Hallow was a convent built without mortar, metal tools or the wheel.", "f6"),   # beside a settled fact
    ("Tarn Hallow was the birthplace of the dynasty.", "f7"),
    # the settled fact with the reading put into it, with a disputed date, or denied
    ("Skeletal evidence reveals that the permanent inhabitants of the royal retreat were immigrants from coastal "
     "regions.", "f5"),
    ("Many people from coastal regions lived permanently at Tarn Hallow from 1420.", "f3"),
    ("Skeletal evidence reveals that no permanent inhabitants of Tarn Hallow were immigrants from coastal regions.",
     "f5"),
    # a date in words, and an order in time
    ("Radiocarbon dating proves people lived at Tarn Hallow in the fifteenth century.", "f3"),
    ("People lived at Tarn Hallow long before it was built.", "f3"),
])
def test_a_disputed_reading_stated_as_settled_is_still_refused_and_the_right_one_is_named(sentence, reading):
    [found] = refused(sentence)
    assert found["claim"] == sentence and f"it states {reading}'s reading as settled" in found["why"]


def test_everyday_words_count_where_the_readings_are_about_them():
    """Whether anyone lived there is the dispute: "people lived" is then the reading itself."""
    held = sheet({"a": "Tarn Hallow was a sanctuary visited by herders, not a place where people lived.",
                  "b": "Tarn Hallow was a permanent settlement with domestic buildings."}, {"a": ["b"]})
    assert refused("People lived at Tarn Hallow.", held)


def test_a_reading_that_says_the_name_did_it_is_held_by_the_name():
    held = sheet({"a": "The tomb was built by Oswin Ferrant for the harvest rites.",
                  "b": "The tomb was built by a guild of masons."}, {"a": ["b"]}, topic="oswin_ferrant_tomb")
    assert refused("Oswin Ferrant built the tomb.", held)


@pytest.mark.parametrize("sentence", [
    # the dispute answered in other words
    "Tarn Hallow was a monastery for nuns.",
    "Tarn Hallow was a fortress.",
    "Tarn Hallow was home to holy women.",
    "Tarn Hallow was King Oswin's holiday palace.",
    "Tarn Hallow was where the dynasty began.",
    # and in a clause of its own after a settled fact
    "The permanent inhabitants of Tarn Hallow were immigrants, and it was a nunnery.",
    # a limit the settled fact does not state
    "Only immigrants from coastal regions were permanent inhabitants of Tarn Hallow.",
    "All permanent inhabitants of Tarn Hallow were immigrants from coastal regions.",
    # a year in words, and a span of time
    "Tarn Hallow was built in fourteen fifty.",
    "People lived at Tarn Hallow for four generations.",
])
def test_a_reading_in_other_words_a_limit_or_a_year_in_words_is_refused(sentence):
    assert refused(sentence)


def test_what_the_undisputed_facts_say_the_thing_is_answers_no_dispute():
    held = sheet({**FACTS, "f9": "Tarn Hallow is a fortified citadel on a ridge."})
    for sentence in ("Tarn Hallow is a hill town.", "Tarn Hallow is the citadel on the ridge."):
        assert refused(sentence, held) == [], sentence
    assert refused("Tarn Hallow is a fortified convent.", held)


@pytest.mark.parametrize("sentence", [
    "Tarn Hallow is a masterpiece of stonework.",
    "Tarn Hallow is the most famous ruin in the country.",
    "Tarn Hallow is a World Heritage Site.",
    "Tarn Hallow is an icon of the Highlands.",
    "Tarn Hallow is a mystery in stone.",
    "Tarn Hallow is a landmark, drawing visitors all year.",
    "Tarn Hallow is the work of a lost civilization.",
    "Tarn Hallow is the ruin of a lost civilization.",
    "Tarn Hallow is a monument to a lost battle.",
    "Tarn Hallow is a monument to the masons.",
    "Tarn Hallow was a feat of engineering.",
    "Tarn Hallow was the work of local masons.",
    "Tarn Hallow was a well-kept secret for centuries.",
    "Tarn Hallow was a surprise to the outside world.",
    "Tarn Hallow was home to people from the coast.",
])
def test_praise_and_what_a_site_is_today_answer_no_dispute(sentence):
    """Each was refused at the second round of rc97's review: a purpose topic could hardly be praised."""
    assert refused(sentence) == []


@pytest.mark.parametrize("sentence", [
    # an answer in the present tense, though the readings say what it was
    "Tarn Hallow is a nunnery.",
    "Tarn Hallow is a fortress.",
    "Tarn Hallow is a royal estate.",
    # an answer beside praise
    "Tarn Hallow is a marvel of a fortress.",
    "Tarn Hallow is a secret royal retreat.",
    "Tarn Hallow was a mystery fortress.",
    "Tarn Hallow is a wonder and a fortress.",
    "Tarn Hallow is a masterpiece of stonework and a fortress.",
    "Tarn Hallow is a ruin, a former nunnery.",
    "Tarn Hallow is a wonder that was once a fortress.",
    "Tarn Hallow is a ruin that served as a nunnery.",
    "Tarn Hallow is the ruin of a nunnery.",
    "Tarn Hallow is the remains of a fortress.",
    "Tarn Hallow are the ruins of an old fortress.",
])
def test_an_answer_in_the_present_tense_or_beside_praise_is_refused(sentence):
    assert refused(sentence)


def test_praise_is_an_answer_where_a_reading_says_it():
    held = sheet({"a": "Tarn Hallow was a monument to a lost battle.", "b": "The hill was a granary for the valley."},
                 {"a": ["b"]})
    assert refused("Tarn Hallow is a monument.", held)


def test_a_verb_of_saying_late_in_a_reading_does_not_make_its_claim_a_source():
    held = sheet({"a": "King Oswin carved the statue, and the causeway records his name.",
                  "b": "A later dynasty restored an older lion, and geologists said rain cut it."}, {"a": ["b"]},
                 topic="stone_king_statue")
    assert refused("King Oswin carved the statue.", held)


@pytest.mark.parametrize("one, other, sentence", [
    ("Grey Hollow was a city of 5,000 people.", "Grey Hollow was a temple with 200 pillars.",
     "Grey Hollow was a city where people lived."),
    ("The stones came from a site 240 kilometres away.", "The stones were left by a glacier within 30 kilometres.",
     "The stones came from a distant site."),
])
def test_readings_that_only_hold_different_figures_are_not_two_dates(one, other, sentence):
    assert refused(sentence, sheet({"a": one, "b": other}, {"a": ["b"]}, topic="grey_hollow"))


@pytest.mark.parametrize("decoy, one, other, sentence", [
    ("The town held prisoners of war in its basalt quarry.", "The carvings show prisoners of war.",
     "The carvings show dancers at a feast.", "The carvings show prisoners of war in basalt."),
    ("The royal family owned a retreat garden with terraces and fountains.", FACTS["f5"], FACTS["f6"],
     "Its royal retreat had a garden with terraces and fountains."),
])
def test_a_settled_fact_with_the_reading_s_words_about_something_else_carries_nothing(decoy, one, other, sentence):
    assert refused(sentence, sheet({"a": one, "b": other, "c": decoy}, {"a": ["b"]}))


@pytest.mark.parametrize("text, years", [
    ("built in fourteen fifty", {1450}), ("nineteen oh-two", {1902}), ("twelve hundred", {1200}),
    ("seventeen eighty-nine", {1789}), ("1420 to 1530", {1420, 1530}), ("70 BC", {70}), ("AD 128", {128}),
    ("1200 metres", set()), ("5,000 people", set()), ("about fifty rooms", set()),
])
def test_years_are_read_in_digits_and_in_words(text, years):
    assert trace_check._years(text) == years


def test_a_disputed_fact_carries_nothing():
    """Only an undisputed fact ends the matter: the same fact with a hedge does not."""
    held = sheet()
    held["facts"] = [dict(f, disputed=True, hedge="by one estimate") if f["id"] == "f8" else f for f in held["facts"]]
    assert refused(FACTS["f8"], held)
