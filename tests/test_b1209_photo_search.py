"""Batch 12-09, lane L5 (items 2 and 3): a redirect title resolves to its item; a new topic's photo searches start
with the subject's bare and native names, and its title keywords name the subject, never its kind.

Offline: every Wikidata answer is a recorded shape, served by a mocked commons._get.
"""
from __future__ import annotations

import json

import pytest

from src import commons
from src import photo_queries as pq

QIN = {"id": "Q910180", "labels": {"en": {"value": "Mausoleum of Qin Shi Huang"}, "zh": {"value": "秦始皇陵"}},
       "aliases": {"en": [{"value": "Qinshihuang Ling"}, {"value": "Mausoleum of the First Qin Emperor"}]},
       "claims": {"P1705": [{"mainsnak": {"datavalue": {"value": {"text": "秦始皇陵", "language": "zh"}}},
                             "rank": "normal"}],
                  "P373": [{"mainsnak": {"datavalue": {"value": "Mausoleum of the First Qin Emperor"}}}]}}
# wbgetentities with normalize=1 for the redirect title (verified live, 2026-12-09)
REDIRECT_ANSWER = {"normalized": {"n": {"from": "Mausoleum of the First Qin Emperor",
                                        "to": "Mausoleum of Qin Shi Huang"}},
                   "entities": {"Q910180": QIN}, "success": 1}
MISSING_ANSWER = {"entities": {"-1": {"site": "enwiki", "title": "No such page", "missing": ""}}, "success": 1}
DISAMBIGUATION_ANSWER = {"entities": {"Q48397": {"id": "Q48397", "labels": {"en": {"value": "Mercury"}}, "claims": {
    "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q4167410"}}}}]}}}}


class _Answer:
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


@pytest.fixture
def wikidata(monkeypatch):
    """commons._get answering `answers[title]` and recording each request's params."""
    calls, answers = [], {}

    def get(url, params=None, **kwargs):
        calls.append(dict(params or {}))
        return _Answer(answers.get((params or {}).get("titles"), MISSING_ANSWER))

    monkeypatch.setattr(commons, "_get", get)
    monkeypatch.setattr(pq, "recorded_anchor", lambda spec: None)
    return calls, answers


# ------------------------------------------------------------------------------------------- item 2: redirects
def test_a_title_is_asked_with_normalize_and_a_qid_is_not():
    assert pq.entity_request({"wikidata_title": "Mausoleum of the First Qin Emperor"})["normalize"] == "1"
    assert "normalize" not in pq.entity_request({"qid": "Q910180"})


def test_a_redirect_title_resolves_to_its_item_and_passes_identity(wikidata):
    calls, answers = wikidata
    answers["Mausoleum of the First Qin Emperor"] = REDIRECT_ANSWER
    spec = pq.structured_spec({"queries": ["Mausoleum of Qin Shi Huang"], "keywords": ["qin shi huang"]},
                              wikipedia_title="Mausoleum of the First Qin Emperor")
    _queries, _keywords, anchor = pq.query_plan(spec)
    assert calls[0]["normalize"] == "1" and calls[0]["titles"] == "Mausoleum of the First Qin Emperor"
    assert anchor["qid"] == "Q910180"
    pq.require_identity(spec, anchor)   # no ValueError


@pytest.mark.parametrize("title, answer", [("No such page", MISSING_ANSWER), ("Mercury", DISAMBIGUATION_ANSWER)])
def test_a_missing_or_disambiguation_title_is_still_refused(wikidata, title, answer):
    _calls, answers = wikidata
    answers[title] = answer
    spec = pq.structured_spec({"queries": [title], "keywords": ["x"]}, wikipedia_title=title)
    anchor = pq.entity_anchor(spec)
    assert anchor == {}
    with pytest.raises(ValueError, match="not an exact English Wikipedia page title"):
        pq.require_identity(spec, anchor)


# --------------------------------------------------------------------------------- item 3: the keyword rule
@pytest.mark.parametrize("keyword, specific", [
    ("roman", False), ("bronze", False), ("mausoleum", False), ("park", False), ("qin", False),
    ("terracotta", False), ("first qin emperor", True), ("qin shi huang", True), ("dodecahedron", True),
    ("petra", True), ("秦始皇陵", True), ("roman bronze", False),
])
def test_a_keyword_is_specific_only_when_a_word_names_the_subject(keyword, specific):
    assert pq.specific_keyword(keyword) is specific


@pytest.mark.parametrize("name, setting, core", [
    ("Mausoleum of Qin Shi Huang", (), "qin shi huang"),
    ("Mausoleum of the First Qin Emperor", (), "qin emperor"),
    ("Roman dodecahedron", (), "dodecahedron"),
    ("Great Wall of China", ("China",), "great wall of china"),   # never the country alone
    ("Pompeii", ("Pompeii", "Campania", "Italy"), "pompeii"),     # a subject that is its own place
    ("Terracotta Army", (), ""),
])
def test_a_names_core_drops_kind_and_setting_words_at_its_ends(name, setting, core):
    assert pq.keyword_core(name, pq.setting_words(*setting)) == core


def test_generic_proposed_keywords_are_rejected():
    # dev: the dodecahedron's "roman" and "bronze" admitted the Met's Roman buckles and spurs
    kept = pq.subject_keywords(["roman", "dodecahedron", "bronze", "tongeren"], ["Roman dodecahedron"],
                               pq.setting_words("Tongeren", "Limburg", "Belgium"))
    assert kept == ["dodecahedron"]
    assert pq.subject_keywords(["roman", "bronze"], ["Roman dodecahedron"]) == ["dodecahedron"]
    assert pq.subject_keywords(["terracotta"], ["Terracotta Army"]) == ["terracotta army"]   # all generic: whole


def test_the_kept_keywords_admit_the_subject_and_not_its_kind():
    keywords = pq.subject_keywords(["roman", "bronze"], ["Roman dodecahedron"])
    names = [commons.normalize(k) for k in keywords]
    for title, admitted in (("File:Roman dodecahedron, Tongeren.jpg", True),
                            ("Roman bronze belt buckle", False), ("Roman bronze spur", False)):
        assert any(k in commons.normalize(title) for k in names) is admitted


# ------------------------------------------------------------------------------- item 3: the new topic's spec
def test_a_new_topics_searches_start_with_its_bare_and_native_names(wikidata):
    _calls, answers = wikidata
    answers["Mausoleum of the First Qin Emperor"] = REDIRECT_ANSWER
    spec = pq.new_topic_spec({"queries": ["Terracotta warriors pit one Lintong"],
                              "keywords": ["qin", "terracotta", "mausoleum", "first qin emperor"]},
                             wikipedia_title="Mausoleum of the First Qin Emperor",
                             places=("Lintong", "Shaanxi", "China"))
    assert spec["queries"] == ["Mausoleum of Qin Shi Huang", "Mausoleum of the First Qin Emperor", "秦始皇陵",
                               "Terracotta warriors pit one Lintong"]
    assert spec["keywords"] == ["qin shi huang", "qin emperor", "秦始皇陵"]
    assert spec["languages"] == ["zh"] and spec["wikidata_title"] == "Mausoleum of the First Qin Emperor"
    assert spec["shot_queries"][0]["query"] == "Mausoleum of Qin Shi Huang overview"   # the plan of the bare name
    assert all(pq.specific_keyword(k) for k in spec["keywords"])


def test_without_wikidata_the_page_title_is_the_bare_name(monkeypatch):
    def down(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(commons, "_get", down)
    spec = pq.new_topic_spec({"queries": ["Roman dodecahedron Tongeren Gallo-Roman Museum"],
                              "keywords": ["roman", "dodecahedron", "bronze", "tongeren"]},
                             wikipedia_title="Roman dodecahedron", places=("Tongeren", "Limburg", "Belgium"))
    assert spec["queries"][0] == "Roman dodecahedron" and spec["keywords"] == ["dodecahedron"]
    assert "languages" not in spec


def test_an_approved_proposal_writes_the_subject_spec(db, tmp_path, monkeypatch, wikidata):
    from src import topic_proposer as tp
    from src.models import ProposedLocation, Source, TopicProposal
    _calls, answers = wikidata
    answers["Mausoleum of the First Qin Emperor"] = REDIRECT_ANSWER
    queries = tmp_path / "image_queries.json"
    queries.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    proposal = TopicProposal(
        slug="first_emperor_tomb", title="The Unopened Tomb of the First Emperor", sub_theme="Ancient Engineering",
        hook="Why has no one opened it?", location=ProposedLocation(
            name="Park at the Mausoleum", city="Lintong", region="Shaanxi", country="China"),
        key_facts=["f1", "f2", "f3", "f4", "f5"], hashtags=["#a"] * 7,
        image_queries=["Park at the Mausoleum of the First Qin Emperor flowers"],
        image_keywords=["mausoleum", "park", "qin"], why_it_works="Visuals.",
        sources=[Source(title="w", url="https://en.wikipedia.org/wiki/Mausoleum_of_the_First_Qin_Emperor")])
    db.set_setting(tp.PENDING_KEY, json.dumps({"first_emperor_tomb": proposal.model_dump(mode="json")}))
    assert tp.add(db, "first_emperor_tomb") == "first_emperor_tomb"
    spec = json.loads(queries.read_text(encoding="utf-8"))["first_emperor_tomb"]
    assert spec["queries"][:3] == ["Mausoleum of Qin Shi Huang", "Mausoleum of the First Qin Emperor", "秦始皇陵"]
    assert spec["keywords"] == ["qin shi huang", "qin emperor", "秦始皇陵"]   # never "mausoleum", "park", "qin"
