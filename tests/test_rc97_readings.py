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


def test_a_disputed_fact_carries_nothing():
    """Only an undisputed fact ends the matter: the same fact with a hedge does not."""
    held = sheet()
    held["facts"] = [dict(f, disputed=True, hedge="by one estimate") if f["id"] == "f8" else f for f in held["facts"]]
    assert refused(FACTS["f8"], held)
