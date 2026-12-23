"""rc88 C: a short start of the subject's name is no name of it (production, Baiae, 2026-12-22).

After /photos N subject Baiae, Wikidata's English label "Baia" was the first name: it was searched first ("Baia"),
and, as the shorter keyword, replaced "baiae" (a keyword is a substring test, and subject_keywords drops a keyword
that contains another). Commons answered 10 of 20 off-topic files (Baia Mare, Baia Sprie, Santa Baia, Vitor Baia,
Baia do Sancho). A name or keyword that is one word beginning a longer word of the subject's names, shorter than a
stem may be (photo_queries.truncation, STEM_MIN), is never searched bare nor kept as a keyword; the page title is
always a name. Offline: Wikidata answers are shapes with placeholder QIDs; the 23 approved sets carry recorded ones.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src import commons
from src import photo_queries as pq


def _item(qid: str, label: str, native=()) -> dict:
    claims = {"P1705": [{"mainsnak": {"datavalue": {"value": {"text": t, "language": lang}}}} for t, lang in native]}
    return {"entities": {qid: {"id": qid, "labels": {"en": {"value": label}}, "claims": claims}}, "success": 1}


class _Answer:
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


@pytest.fixture
def wikidata(monkeypatch):
    answers: dict = {}
    monkeypatch.setattr(commons, "_get", lambda url, params=None, **k: _Answer(answers[params["titles"]]))
    monkeypatch.setattr(pq, "recorded_anchor", lambda spec: None)
    return answers


# The production proposal's searches and keywords (rc87 identity shapes) and the page as the operator set it
BAIAE = {"queries": ["Baiae", "Parco archeologico sommerso di Baia"], "keywords": ["baiae", "baia", "roman", "villa"]}
PLACES = ("Bacoli", "Campania", "Italy")


@pytest.mark.parametrize("label", ["Baia", "Baiae"])
def test_baiae_is_searched_first_and_baia_alone_is_no_keyword(wikidata, label):
    wikidata["Baiae"] = _item("Q9000002", label)   # production answered "Baia"
    spec = pq.new_topic_spec(dict(BAIAE), wikipedia_title="Baiae", places=PLACES, city="Bacoli")
    assert spec["queries"][0] == "Baiae" and "Baia" not in spec["queries"]
    assert "baia" not in spec["keywords"] and "baiae" in spec["keywords"]
    assert spec["subject_derived"]["names"] == ["Baiae"]
    assert spec["shot_queries"][0]["query"] == "Baiae overview"
    # a qualified search that holds the short word is still asked
    assert "Parco archeologico sommerso di Baia" in spec["queries"]


def test_the_operator_command_drops_the_short_label_it_put_in_before(wikidata):
    # The stored production spec: names ["Baia", "Baiae"], keyword "baia"; /photos N subject Baiae again cleans it
    wikidata["Baiae"] = _item("Q9000002", "Baia")
    stored = {"wikidata_title": "Baiae", "qid": "Q9000002", "queries": ["Baia", "Baiae", *BAIAE["queries"][1:]],
              "keywords": ["baia", "roman", "villa"],
              "subject_derived": {"names": ["Baia", "Baiae"], "keywords": ["baia", "baiae"], "languages": []}}
    fixed = pq.with_subject_page(stored, "Baiae", pq.subject_names("Baiae"), places=PLACES, city="Bacoli")
    assert fixed["queries"][:2] == ["Baiae", "Parco archeologico sommerso di Baia"]
    assert "baia" not in fixed["keywords"] and "baiae" in fixed["keywords"]


@pytest.mark.parametrize("text, names, short", [
    ("Baia", ["Baiae"], True),
    ("baia", ["Parco Baiae"], True),
    ("Baiae", ["Baiae"], False),            # the name itself
    ("trepan", ["trepanning"], False),      # as long as a stem may be (STEM_MIN): a stem, not a truncation
    ("Baia Mare", ["Baiae"], False),        # more than one word: judged by the keyword rule
    ("kailash", ["Kailasa Temple"], False),  # another spelling, not a start
    ("秦始", ["秦始皇陵"], False),             # a script without spaces: one word is a whole name
])
def test_a_truncation_is_a_short_start_of_a_longer_name_word(text, names, short):
    assert pq.truncation(text, names) is short


def test_a_native_name_that_is_a_short_start_of_the_page_is_dropped_too(wikidata):
    wikidata["Baiae"] = _item("Q9000002", "Baiae", native=[("Baia", "it")])
    spec = pq.new_topic_spec({"queries": [], "keywords": []}, wikipedia_title="Baiae", places=PLACES)
    assert spec["queries"] == ["Baiae"] and spec["keywords"] == ["baiae"]


SETS = json.loads((Path(__file__).parent / "fixtures" / "b1209_l5_photo_sets.json")
                  .read_text(encoding="utf-8"))["topics"]


def test_no_name_of_the_23_approved_sets_is_a_truncation():
    # Measured (docs/reviews/rc88-planner-2026-12-22): every recorded label, native and official name kept
    for slug, topic in SETS.items():
        for answer in topic["wikidata"].values():
            for entity in answer["entities"].values():
                label = (entity.get("labels", {}).get("en") or {}).get("value", "")
                found = {"label": label, "native": [
                    (c["mainsnak"]["datavalue"]["value"]["text"], c["mainsnak"]["datavalue"]["value"]["language"])
                    for prop in ("P1705", "P1448") for c in entity.get("claims", {}).get(prop, [])
                    if isinstance(c.get("mainsnak", {}).get("datavalue", {}).get("value"), dict)]}
                names, _parts, _langs = pq._page_names(topic["wikipedia_title"], found, tuple(topic["places"]))
                every = [n for n in [label, topic["wikipedia_title"], *[t for t, _ in found["native"]]] if n]
                assert names == list(dict.fromkeys(every))[:pq.NAMES_MAX], slug


@pytest.mark.parametrize("page, native, first, also", [("Ur", "Urim", "Ur", "Urim"),
                                                        ("Troy", "Troya", "Troy", "Troya")])
def test_the_pages_own_name_is_always_searched_first(wikidata, page, native, first, also):
    """Review R6: a page whose other name extends it (Ur, "Urim"; Troy, "Troya") keeps its own name as the first
    search; the truncation rule never drops the page."""
    wikidata[page] = _item("Q9000101", page, [(native, "und")])
    spec = pq.new_topic_spec({"queries": [f"{page} ruins"], "keywords": [page.lower()]}, wikipedia_title=page,
                             places=("", "", ""), city="")
    assert spec["queries"][:2] == [first, also] and spec["subject_derived"]["names"][0] == page
