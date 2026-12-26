"""Batch 12-09, lane L5 (items 2 and 3): a redirect title resolves to its item; a new topic's photo searches start
with the subject's bare and native names, and its title keywords name the subject, never its kind.

Offline: every Wikidata answer is a recorded shape, served by a mocked commons._get.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src import commons
from src import photo_queries as pq
from src.credits import names_any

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
        params = params or {}
        return _Answer(answers.get(params.get("titles") or "ids:" + str(params.get("ids")), MISSING_ANSWER))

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
    ("roman", False), ("bronze", False), ("mausoleum", False), ("park", False), ("qin", False), ("site", False),
    ("terracotta", False), ("mechanism", False), ("steel", False), ("concrete", False), ("lines", False),
    ("underground", False), ("first qin emperor", True), ("qin shi huang", True), ("dodecahedron", True),
    ("icehouse", True), ("meybod", True), ("pozzolana", True), ("秦始皇陵", True), ("roman bronze", False),
])
def test_a_keyword_is_specific_only_when_a_word_names_the_subject(keyword, specific):
    assert pq.specific_keyword(keyword) is specific


def test_a_common_word_is_specific_only_as_a_proper_name_of_the_subject():
    assert not pq.specific_keyword("pantheon")
    assert pq.specific_keyword("pantheon", proper=pq.proper_words(["Pantheon"]))
    # rc87: a search is no name (a name of common words alone names its subject only whole: kind_words)
    assert pq.specific_keyword("pantheon", proper=pq.proper_words([], ["Pantheon Rome dome interior"]))
    assert pq.common_word("steel") and not pq.common_word("damascus steel")


@pytest.mark.parametrize("name, setting, core", [
    ("Mausoleum of Qin Shi Huang", (), "qin shi huang"),
    ("Mausoleum of the First Qin Emperor", (), "qin emperor"),
    ("Roman dodecahedron", (), "dodecahedron"),
    # review F2: a word of the subject's own place stays in its name; never one common word
    ("Antikythera mechanism", ("Antikythera", "Aegean Sea", "Greece"), "antikythera mechanism"),
    ("Nazca lines", ("Nazca", "Ica", "Peru"), "nazca lines"),
    ("Derinkuyu underground city", ("Derinkuyu", "Nevşehir / Cappadocia", "Turkey"), "derinkuyu underground"),
    ("Damascus steel", ("Damascus", "", "Syria"), "damascus steel"),
    ("Roman concrete", ("Rome", "Lazio", "Italy"), "roman concrete"),
    ("Great Wall of China", ("", "", "China"), "great wall of china"),   # never the country alone
    ("Pompeii", ("Pompeii", "Campania", "Italy"), ""),   # its place alone: named by a proposed keyword (below)
    ("Terracotta Army", (), "terracotta army"),                           # a proper name of generic words
    ("terracotta army", (), ""),                                          # ... which lower case does not write
    # review F3: hyphens and apostrophes kept as commons.normalize keeps them in the titles
    ("Mont-Saint-Michel", ("", "Normandy", "France"), "mont-saint-michel"),
    ("Xi'an City Wall", ("Xi'an", "Shaanxi", "China"), "xi'an city wall"),
    # review R2-5: an apostrophe inside a word keeps it one word, never "fortifications of xi" (+ "an", an article)
    ("Fortifications of Xi'an", ("Xi'an", "Shaanxi", "China"), "fortifications of xi'an"),
])
def test_a_names_core(name, setting, core):
    words = pq.setting_words(*setting)
    assert pq.keyword_core(name, words, pq.proper_words([name])) == core


@pytest.mark.parametrize("name, title", [
    ("Mont-Saint-Michel", "File:Mont-Saint-Michel at dusk.jpg"),
    ("Xi'an City Wall", "File:Xi'an City Wall south gate.jpg"),
])
def test_a_hyphenated_or_apostrophised_name_admits_its_titles(name, title):
    (keyword,) = pq.subject_keywords([], [name], pq.setting_words("Xi'an", "France"))
    pages = [{"title": title}]
    assert [p["title"] for p in pages if commons.normalize(keyword) in commons.normalize(p["title"])] == [title]


@pytest.mark.parametrize("core, stem", [("dodecahedron", "dodecahedr"), ("trepanning", "trepan"),
                                        ("yakhchal", ""), ("qin shi huang", ""), ("petra", "")])
def test_a_single_word_core_admits_its_inflections_by_its_stem(core, stem):
    assert pq.stem(core) == stem


def test_generic_proposed_keywords_are_dropped_and_specific_ones_kept_off_name():
    # review F1: off-name but specific proposals stay (icehouse); generic ones never (roman, bronze, site)
    places = ("Meybod", "Yazd", "Iran")
    kept = pq.subject_keywords(["yakhchal", "meybod", "icehouse", "persian"], ["Yakhchāl"],
                               pq.setting_words(*places))
    assert kept == ["yakhchal", "icehouse"]   # "meybod": a place word, unless the topic's own town (below)
    assert pq.subject_keywords(["yakhchal", "meybod", "icehouse", "persian"], ["Yakhchāl"], pq.setting_words(*places),
                               town=pq.town_words("Meybod", places)) == ["yakhchal", "meybod", "icehouse"]
    assert pq.subject_keywords(["roman", "bronze", "artifact", "site"], ["Roman dodecahedron"]) == ["dodecahedr"]


def test_a_proposal_of_setting_words_alone_is_dropped_unless_the_subjects_own_name_says_it():
    # lander ruling (round 2): a region word admits every file of its region
    setting = pq.setting_words("Xi'an", "Shaanxi Province", "China")
    assert pq.subject_keywords(["shaanxi", "xi an", "china", "lintong"], ["Mausoleum of Qin Shi Huang"],
                               setting) == ["qin shi huang", "lintong"]
    # ... but a place word of the subject's own name names it (Antikythera mechanism, found off Antikythera)
    assert pq.subject_keywords(["antikythera"], ["Antikythera mechanism"],
                               pq.setting_words("Antikythera", "Aegean Sea", "Greece")) == ["antikythera"]


@pytest.mark.parametrize("city, places, town", [
    ("Meybod", ("Meybod", "Yazd", "Iran"), {"meybod"}),
    ("Xi'an", ("Xi'an", "Shaanxi Province", "China"), {"xi'an", "xian", "xi", "an"}),   # one word, and its folds
    ("Pushkin", ("Pushkin", "Pushkin", "Russia"), set()),          # a "city" that is its region too
    ("Karnataka", ("Karnataka", "Karnataka", "India"), set()),
    ("Mexico City", ("Mexico City", "", "Mexico"), {"city"}),      # never its country's word ("city" is generic)
    ("", ("", "Shaanxi", "China"), set()),
])
def test_the_topics_own_town_is_its_city_alone(city, places, town):
    assert pq.town_words(city, places) == town


def test_a_proposal_of_the_topics_own_town_is_kept_but_never_its_region_or_another_town():
    # lander ruling (round 3): a town bounds what it admits (the vision review screens it); a region or country never
    places = ("Xi'an", "Shaanxi Province", "China")
    town = pq.town_words("Xi'an", places)
    assert pq.subject_keywords(["shaanxi", "xi an", "china", "lintong"], ["Mausoleum of Qin Shi Huang"],
                               pq.setting_words(*places), town=town) == ["qin shi huang", "xi an", "lintong"]
    places = ("Lintong", "Shaanxi", "China")    # the town is Lintong: "xi an" is another town's name, never admitted
    assert pq.subject_keywords(["shaanxi", "china", "lintong"], ["Mausoleum of Qin Shi Huang"],
                               pq.setting_words(*places),
                               town=pq.town_words("Lintong", places)) == ["qin shi huang", "lintong"]
    places = ("Tongeren", "Limburg", "Belgium")
    assert pq.subject_keywords(["dodecahedron", "tongeren", "limburg", "belgium"], ["Roman dodecahedron"],
                               pq.setting_words(*places),
                               town=pq.town_words("Tongeren", places)) == ["dodecahedr", "tongeren"]




@pytest.mark.parametrize("names, places, proposed, queries, title", [
    # review F1, the real titles it lost: a specific proposal off the cited page's name, or the name's inflection
    (["Yakhchāl"], ("Meybod", "Yazd", "Iran"), ["yakhchal", "meybod", "icehouse", "persian"], [],
     "File:Yakhchāl of Kashmar2021-04-05 7.jpg"),
    (["Trepanning"], ("", "", ""), [], [], "File:Trepanned skull, Neolithic.jpg"),
    (["Trepanning"], ("", "", ""), ["trephin"], [], "File:Trephined skull of a woman.jpg"),
    (["Roman dodecahedron"], ("Tongeren", "Limburg", "Belgium"), [], [], "File:Roman dodecahedra (Lyon).jpg"),
    (["Roman concrete"], ("Rome", "Lazio", "Italy"), ["pantheon"], ["Pantheon Rome dome interior"],
     "File:Dome Interior of the Pantheon, Rome.jpg"),
    (["Early thermal weapons"], ("", "", ""), ["skylitzes", "dromon"], [],
     "File:Greek fire, Madrid Skylitzes.jpg"),
])
def test_the_review_titles_are_admitted(names, places, proposed, queries, title):
    keywords = pq.subject_keywords(proposed, names, pq.setting_words(*places), queries=queries)
    assert any(k in commons.normalize(title) for k in keywords), keywords


def test_a_subject_that_is_its_own_place_is_named_by_its_proposal_or_its_name_whole():
    setting = pq.setting_words("Pompeii", "Campania", "Italy")
    assert pq.subject_keywords(["pompeii", "italy"], ["Pompeii"], setting) == ["pompeii"]   # "italy": a common word
    assert pq.subject_keywords([], ["Pompeii"], setting) == ["pompeii"]


def test_the_kept_keywords_admit_the_subject_and_not_its_kind():
    keywords = pq.subject_keywords(["roman", "bronze"], ["Roman dodecahedron"])
    for title, admitted in (("File:Roman dodecahedron, Tongeren.jpg", True),
                            ("File:Roman dodecahedra (Lyon).jpg", True),
                            ("Roman bronze belt buckle", False), ("Roman bronze spur", False)):
        assert any(k in commons.normalize(title) for k in keywords) is admitted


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
    assert "names_unchecked" not in spec


def test_the_subjects_parts_are_its_names_too(wikidata):
    calls, answers = wikidata
    qin = {**QIN, "claims": {**QIN["claims"], "P527": [{"mainsnak": {"datavalue": {"value": {"id": "Q47672"}}}}]}}
    answers["Mausoleum of the First Qin Emperor"] = {"entities": {"Q910180": qin}}
    answers["ids:Q47672"] = {"entities": {"Q47672": {"id": "Q47672", "labels": {"en": {"value": "Terracotta Army"}}}}}
    spec = pq.new_topic_spec({"queries": [], "keywords": []}, wikipedia_title="Mausoleum of the First Qin Emperor")
    assert calls[1]["ids"] == "Q47672" and "Terracotta Army" in spec["queries"]
    assert "terracotta army" in spec["keywords"]


def test_without_wikidata_the_spec_says_its_names_were_not_checked(monkeypatch, caplog):
    waits = []

    def down(*a, **k):
        waits.append(k.get("max_wait"))
        raise RuntimeError("429 Too Many Requests")
    monkeypatch.setattr(commons, "_get", down)
    with caplog.at_level("WARNING", logger="src.photo_queries"):
        spec = pq.new_topic_spec({"queries": ["Roman dodecahedron Tongeren Gallo-Roman Museum"],
                                  "keywords": ["roman", "dodecahedron", "bronze", "tongeren"]},
                                 wikipedia_title="Roman dodecahedron", places=("Tongeren", "Limburg", "Belgium"),
                                 city="Tongeren")
    assert spec["queries"][0] == "Roman dodecahedron" and spec["keywords"] == ["dodecahedr", "tongeren"]   # its town
    assert "Roman dodecahedron" in spec["names_unchecked"] and "names not checked" in caplog.text
    assert waits == [60]   # a rate limit is waited out (commons._get honours HTTP 429 Retry-After) for up to a minute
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
    monkeypatch.setattr("src.idea_pool.gate", lambda *a, **k: "")   # proven and allowed (tests/test_rc93_ideas.py)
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


# ------------------------------------------------------------------ item 3: the 23 approved photo sets (review)
# Every operator-approved photo set on dev (reviewed credits.json), re-specced offline from its topic's proposed
# searches and keywords, places and recorded Wikidata answers (tests/fixtures/b1209_l5_photo_sets.json), its kept
# photos admitted as commons.candidates and museum_sources.search_all admit them.
SETS = json.loads((Path(__file__).parent / "fixtures" / "b1209_l5_photo_sets.json")
                  .read_text(encoding="utf-8"))["topics"]
SCENE_MIN = 9
# Sets under SCENE_MIN. roman_dodecahedra (lander ruling, round 2: accepted): its two other kept photos show the museum
# building ("Gallo-Roman Museum of Tongres"), Context-class shots only a generic keyword ("roman") admitted.
BELOW = {"roman_dodecahedra": 8}


def _respec(monkeypatch, topic):
    def get(url, params=None, **kwargs):
        key = params.get("titles") or "ids:" + params["ids"]
        return _Answer(topic["wikidata"][key])
    monkeypatch.setattr(commons, "_get", get)
    return pq.new_topic_spec({"queries": topic["queries"], "keywords": topic["keywords"]},
                             wikipedia_title=topic["wikipedia_title"], places=tuple(topic["places"]),
                             city=topic["places"][0])


@pytest.fixture(scope="module")
def respecced():
    mp = pytest.MonkeyPatch()
    try:
        return {slug: _respec(mp, topic) for slug, topic in SETS.items()}
    finally:
        mp.undo()


def test_the_approved_sets_are_still_admitted(respecced):
    keywords = {slug: [commons.normalize(k) for k in spec["keywords"]] for slug, spec in respecced.items()}
    admitted = {slug: sum(names_any(commons.normalize(title), keywords[slug]) for title in topic["kept"])
                for slug, topic in SETS.items()}
    kept = sum(len(t["kept"]) for t in SETS.values())
    assert (len(SETS), kept) == (23, 304)
    assert sum(admitted.values()) >= 0.9 * kept
    for slug, topic in SETS.items():
        if len(topic["kept"]) >= SCENE_MIN:
            assert admitted[slug] >= BELOW.get(slug, SCENE_MIN), slug


def test_no_keyword_of_the_approved_sets_is_one_common_word(respecced):
    for slug, topic in SETS.items():
        names = [topic["wikipedia_title"]] + [e.get("labels", {}).get("en", {}).get("value", "")
                                              for a in topic["wikidata"].values() for e in a["entities"].values()]
        proper = pq.proper_words(names, topic["queries"])
        for keyword in respecced[slug]["keywords"]:
            assert not pq.common_word(keyword, proper), (slug, keyword)
            assert keyword not in {"mechanism", "lines", "underground", "steel", "concrete", "roman", "bronze"}


# ------------------------------------------------------------------ L5b: the round 2 review's follow-ups
def test_a_searchs_first_word_is_no_proper_name_unless_a_name_follows_it():
    # review R2-1: "Steel blade Damascus pattern" capitalises "Steel" as every sentence does
    setting = pq.setting_words("Damascus", "Levant", "Syria")
    assert pq.subject_keywords(["damascus steel", "steel", "mechanism"], ["Damascus steel"], setting,
                               queries=["Steel blade Damascus pattern", "Mechanism fragment"]) == ["damascus steel"]
    assert pq.proper_words([], ["Steel blade Damascus pattern"]) == {"damascus"}
    # ... while a run of names keeps its first word a name (the Roman concrete set's Pantheon, 20/20 below)
    assert pq.subject_keywords(["pantheon", "caesarea", "portus"], ["Roman concrete"],
                               pq.setting_words("Rome", "Lazio", "Italy"),
                               queries=["Pantheon Rome dome interior", "Caesarea Maritima harbour",
                                        "Portus Roman harbour"]) == ["roman concrete", "pantheon", "caesarea", "portus"]
    assert pq.proper_words([], ["Pantheon Rome dome interior", "dome of the Pantheon"]) >= {"pantheon", "rome"}


@pytest.mark.parametrize("part, names", [
    ("steel", False), ("wrought iron", False), ("gold leaf", False), ("monkey", False),   # materials, common things
    ("Terracotta Army", True), ("Nazca hummingbird", True), ("Hofrat Ouadane", True), ("hummingbird", True),
])
def test_a_part_names_one_thing_of_its_own(part, names):
    # review R2-4: a part is searched and keyed only when it names one thing (never a material, single or not)
    assert pq.naming_part(part) is names


def test_a_material_part_is_neither_searched_nor_a_keyword(wikidata):
    calls, answers = wikidata
    steel = {"id": "Q1033855", "labels": {"en": {"value": "Damascus steel"}}, "claims": {
        "P527": [{"mainsnak": {"datavalue": {"value": {"id": i}}}} for i in ("Q11427", "Q1366389")]}}
    answers["Damascus steel"] = {"entities": {"Q1033855": steel}}
    answers["ids:Q11427|Q1366389"] = {"entities": {
        "Q11427": {"id": "Q11427", "labels": {"en": {"value": "steel"}}},
        "Q1366389": {"id": "Q1366389", "labels": {"en": {"value": "wrought iron"}}}}}
    spec = pq.new_topic_spec({"queries": ["Damascus steel blade"], "keywords": []}, wikipedia_title="Damascus steel",
                             places=("Damascus", "Levant", "Syria"), city="Damascus")
    assert calls[1]["ids"] == "Q11427|Q1366389"
    assert not {"steel", "wrought iron"} & {q.casefold() for q in spec["queries"]}
    assert spec["keywords"] == ["damascus steel"]


@pytest.mark.parametrize("keyword, title, admitted", [
    ("xi an", "File:Xi'an City Wall south gate.jpg", True),             # review R2-2: folded alike on both sides
    ("xi an", "File:Xi\u2019an bell tower.jpg", True),
    ("xi'an city wall", "File:Xian city wall at night.jpg", True),
    ("xi'an city wall", "File:Xi an city wall.jpg", True),
    ("mont-saint-michel", "File:Mont Saint Michel from the bay.jpg", True),
    ("xi an", "File:Xianyang museum.jpg", False),                      # never another word
    ("xi'an", "File:Xianyang museum.jpg", True),                       # ... as the plain test already admitted
    ("antikythera", "File:Antikythera fragment A.jpg", True),
    ("dromon", "File:Galley at sea.jpg", False),
])
def test_a_keyword_matches_a_title_with_hyphens_and_apostrophes_folded(keyword, title, admitted):
    assert names_any(commons.normalize(title), [keyword]) is admitted


def test_the_candidates_and_the_museums_fold_alike():
    from src import museum_sources
    page = {"title": "File:Xi'an City Wall south gate.jpg", "imageinfo": [{
        "width": 3000, "height": 2500, "size": 2_000_000, "mime": "image/jpeg",
        "url": "https://upload.wikimedia.org/fixture.jpg", "extmetadata": {"LicenseShortName": {"value": "CC0"}}}]}
    assert [c["title"] for c in commons.candidates([page], ["xi an"])] == [page["title"]]
    assert museum_sources._names_subject({"title": "Model of the Xian city wall", "description": ""},
                                         ["xi'an city wall"])
    assert not museum_sources._names_subject({"title": "Xianyang bronze", "description": ""}, ["xi an"])
