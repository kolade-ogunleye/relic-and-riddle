"""rc87, photo identity (production evidence 20-21 Dec 2026).

A. An approved proposal that cited no English Wikipedia page had its display title taken for its subject page
   (topic_proposer._wikipedia_title fell back to the hook title): it became spec.wikidata_title and the first photo
   search. The page is now the first exact page among the cited pages and the proposal's own searches; without one
   the spec says so and nothing stands in for it.
B/C. A museum's search answers any object whose text has a word of the search, and the topic's title keywords
   admitted them: "tunnel" (capitalised in "Tunnel of Eupalinos", so taken for a proper name) admitted Met photos of
   other tunnels. A word of the subject's kind is no proper name of it (kind_words), and a museum's object is
   admitted only by a keyword that names the subject (naming_keywords).
Operator path: /photos N subject <page title> sets a topic's page (checked on Wikidata first) and the topic's photo
   card shows it.

Offline: every Wikidata answer is a shape served by a mocked commons._get; the QIDs are placeholders. The Met titles
are shapes of the production case (other tunnels, a generic object), not the recorded titles.
"""
from __future__ import annotations

import json

import pytest

from scripts import fetch_commons_images as fetch
from src import commons, config, museum_sources
from src import photo_queries as pq
from src import topic_proposer as tp
from src.credits import normalize
from src.models import ProposedLocation, Source, TopicProposal

MISSING = {"entities": {"-1": {"site": "enwiki", "title": "x", "missing": ""}}, "success": 1}


def _item(qid: str, label: str) -> dict:
    return {"entities": {qid: {"id": qid, "labels": {"en": {"value": label}}, "claims": {}}}, "success": 1}


# The three production topics' subjects: their real pages, and the titles the proposals carried
# A wrong page that is a real item (review R1): its native name is searched, a keyword and its language
QUTB = _item("Q9000006", "Qutb Minar")
QUTB["entities"]["Q9000006"]["claims"] = {"P1705": [{"mainsnak": {"datavalue": {"value": {
    "text": "कुतुब मीनार", "language": "hi"}}}}]}
PAGES = {"Iron pillar of Delhi": _item("Q9000001", "Iron pillar of Delhi"),
         "Qutb Minar": QUTB,
         # wbgetentities normalize=1: the title as Wikipedia writes it (its first letter, a redirect's target)
         "iron pillar of delhi": {**_item("Q9000001", "Iron pillar of Delhi"), "normalized": {
             "n": {"from": "iron pillar of delhi", "to": "Iron pillar of Delhi"}}},
         "Baiae": _item("Q9000002", "Baiae"),
         "Las Médulas": _item("Q9000003", "Las Médulas"),
         "Tunnel of Eupalinos": _item("Q9000004", "Tunnel of Eupalinos"),
         # a disambiguation page (P31 Q4167410) names no subject
         "Mercury": {"entities": {"Q9000005": {"id": "Q9000005", "labels": {"en": {"value": "Mercury"}}, "claims": {
             "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q4167410"}}}}]}}}}}


@pytest.fixture
def wikidata(monkeypatch):
    calls = []

    class Answer:
        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    def get(url, params=None, **kwargs):
        calls.append(dict(params or {}))
        return Answer(PAGES.get((params or {}).get("titles"), MISSING))

    monkeypatch.setattr(commons, "_get", get)
    monkeypatch.setattr(pq, "recorded_anchor", lambda spec: None)
    return calls


def _proposal(slug, title, queries, keywords, location, sources=("https://www.example.org/history",)):
    return TopicProposal(
        slug=slug, title=title, sub_theme="Ancient Engineering", hook="A hook.",
        location=ProposedLocation(**dict(zip(("name", "city", "region", "country"), location, strict=True))),
        key_facts=["f1", "f2", "f3", "f4", "f5"], hashtags=["#a"] * 7, image_queries=list(queries),
        image_keywords=list(keywords), why_it_works="Visuals.",
        sources=[Source(title="s", url=u) for u in sources])


PROPOSALS = {
    "Iron pillar of Delhi": _proposal(
        "rust_proof_iron_pillar_of_delhi", "The Rust-Proof Iron Pillar of Delhi",
        ["Iron pillar of Delhi", "Qutb Minar iron pillar"], ["iron pillar", "qutb", "iron", "pillar"],
        ("Qutb complex", "Delhi", "Delhi", "India")),
    "Baiae": _proposal(
        "baiae_sunken_roman_resort", "Baiae: The Sunken Roman Resort",
        ["Baiae", "Parco archeologico sommerso di Baia"], ["baiae", "baia", "roman", "villa"],
        ("Baiae", "Bacoli", "Campania", "Italy")),
    "Las Médulas": _proposal(
        "ruina_montium_las_medulas", "Ruina Montium: Rome's Mountain-Wrecking Gold Mine",
        ["Ruina montium gold mine Spain", "Las Médulas"], ["medulas", "ruina montium", "gold", "mine"],
        ("Las Médulas", "Carucedo", "Castile and León", "Spain")),
}


def _spec_of(p: TopicProposal) -> dict:
    return pq.new_topic_spec({"queries": p.image_queries, "keywords": p.image_keywords},
                             candidates=tp._subject_pages(p),
                             places=(p.location.city, p.location.region, p.location.country), city=p.location.city)


# ------------------------------------------------------------------------------------------------- A: the page
@pytest.mark.parametrize("page", sorted(PROPOSALS))
def test_the_three_production_topics_resolve_to_their_real_pages(wikidata, page):
    p = PROPOSALS[page]
    spec = _spec_of(p)
    assert spec["wikidata_title"] == page and spec["queries"][0] == page   # the subject's name searched first
    assert p.title.casefold() not in {q.casefold() for q in spec["queries"]}   # the display title is never searched
    assert "subject_unresolved" not in spec
    asked = [c["titles"] for c in wikidata]
    assert p.title not in asked and asked[-1] == page   # the first exact page among its own searches


def test_an_approved_proposal_takes_its_page_from_its_own_searches(db, tmp_path, monkeypatch, wikidata):
    queries = tmp_path / "image_queries.json"
    queries.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    p = PROPOSALS["Iron pillar of Delhi"]
    db.set_setting(tp.PENDING_KEY, json.dumps({p.slug: p.model_dump(mode="json")}))
    assert tp.add(db, p.slug) == p.slug
    spec = json.loads(queries.read_text(encoding="utf-8"))[p.slug]
    assert spec["wikidata_title"] == "Iron pillar of Delhi" and spec["queries"][0] == "Iron pillar of Delhi"
    assert spec["shot_queries"][0]["query"] == "Iron pillar of Delhi overview"
    assert not {"iron", "pillar"} & set(spec["keywords"])   # the subject's kind and material name no subject


def test_a_cited_page_still_comes_first(wikidata):
    p = PROPOSALS["Baiae"].model_copy(update={"sources": [Source(title="w", url="https://en.wikipedia.org/wiki/Baiae")]})
    assert tp._subject_pages(p)[0] == "Baiae" and _spec_of(p)["wikidata_title"] == "Baiae"


def test_without_an_exact_page_the_spec_says_so_and_the_fetch_is_held(wikidata):
    p = PROPOSALS["Las Médulas"].model_copy(update={"image_queries": ["Ruina montium gold mine Spain"]})
    spec = _spec_of(p)
    assert "wikidata_title" not in spec and spec["queries"][0] == "Ruina montium gold mine Spain"
    assert spec["subject_unresolved"] == "no exact English Wikipedia page among: Ruina montium gold mine Spain"
    assert spec["keywords"] and p.title.casefold() not in {q.casefold() for q in spec["queries"]}
    with pytest.raises(ValueError, match="/photos N subject"):
        pq.require_identity(spec, pq.entity_anchor(spec))


def test_when_wikidata_does_not_answer_the_first_candidate_is_checked_at_the_fetch(monkeypatch):
    asked = []

    def down(url, params=None, **kwargs):
        asked.append(params["titles"])
        raise RuntimeError("503")
    monkeypatch.setattr(commons, "_get", down)
    spec = _spec_of(PROPOSALS["Baiae"])
    assert asked == ["Baiae"]   # never asked again for the next candidate while it is down
    assert spec["wikidata_title"] == "Baiae" and "Baiae" in spec["names_unchecked"]


def test_no_more_than_four_candidates_are_asked(wikidata):
    page, found = pq.subject_page([f"Candidate {i}" for i in range(9)])
    assert (page, len(wikidata)) == ("", pq.SUBJECT_PAGES_MAX) and len(found["tried"]) == 4


# ------------------------------------------------------------------------------------------ B/C: the keywords
EUPALINOS = {"wikidata_title": "Tunnel of Eupalinos", "queries": ["Tunnel of Eupalinos", "Eupalinos Tunnel Samos"],
             "keywords": ["eupalinos", "eupalinian", "tunnel"]}   # as the production spec admitted "tunnel"
MET = [
    {"title": "Sutro Tunnel, Comstock Lode, Nevada (The Met 1)", "description": "1868, Albumen silver print"},
    {"title": "Railway tunnel at Vienne (The Met 2)", "description": "1850s, Salted paper print"},
    {"title": "Entrance of a tunnel (The Met 3)", "description": "Photographs"},
    {"title": "The Tunnel of Eupalinos, Samos (The Met 4)", "description": "Gelatin silver print"},
    {"title": "Aqueduct of Eupalinos (The Met 5)", "description": "Photographs"},
]


def test_a_kind_word_of_the_subjects_name_is_no_proper_name():
    assert pq.kind_words(["Tunnel of Eupalinos"]) == {"tunnel"}
    assert pq.kind_words(["Lycurgus Cup"]) == {"cup"} and "delhi" not in pq.kind_words(["Iron pillar of Delhi"])
    assert pq.kind_words(["Pantheon"]) == set() and pq.kind_words(["Kailasa Temple, Ellora"]) == {"temple"}
    assert "tunnel" not in pq.proper_words(["Tunnel of Eupalinos"], ["Eupalinos Tunnel Samos"])
    assert "eupalinos" in pq.proper_words(["Tunnel of Eupalinos"])


def test_a_new_spec_keeps_no_kind_word_alone():
    keywords = pq.subject_keywords(["eupalinos", "eupalinian", "tunnel"], ["Tunnel of Eupalinos"],
                                   pq.setting_words("Pythagoreio", "Samos", "Greece"),
                                   queries=EUPALINOS["queries"])
    assert keywords == ["eupalinos", "eupalinian"]
    assert pq.subject_keywords(["lycurgus cup", "cup"], ["Lycurgus Cup"]) == ["lycurgus cup"]   # never every cup


def test_a_museum_object_is_kept_only_when_it_names_the_subject():
    keywords = [normalize(k) for k in EUPALINOS["keywords"]]
    before = [c["title"] for c in MET if museum_sources._names_subject(c, keywords)]
    assert len(before) == 5   # the defect: every tunnel answered
    naming = [normalize(k) for k in pq.naming_keywords(EUPALINOS)]
    assert naming == ["eupalinos", "eupalinian"]
    kept = [c["title"] for c in MET if museum_sources._names_subject(c, naming)]
    assert kept == ["The Tunnel of Eupalinos, Samos (The Met 4)", "Aqueduct of Eupalinos (The Met 5)"]


def test_a_vague_group_object_is_not_kept():
    spec = {"wikidata_title": "Lycurgus Cup", "queries": ["Lycurgus Cup"], "keywords": ["lycurgus cup", "cup"]}
    objects = [{"title": "Cup (The Met 6)"}, {"title": "Glass cup with handles (The Met 7)"},
               {"title": "Lycurgus Cup, electrotype copy (The Met 8)"}]
    naming = [normalize(k) for k in pq.naming_keywords(spec)]
    assert [o["title"] for o in objects if museum_sources._names_subject(o, naming)] == [objects[2]["title"]]


def test_the_shipped_specs_keep_every_museum_keyword_that_names_their_subject():
    shipped = json.loads((config.TOPICS_DIR / "image_queries.json").read_text(encoding="utf-8"))
    dropped = {slug: sorted(set(spec["keywords"]) - set(pq.naming_keywords(spec)))
               for slug, spec in shipped.items() if isinstance(spec, dict) and spec.get("keywords")
               and "commons_categories" not in spec}   # rc92's: "great pyramid" admits Commons' titles, no museum's
    assert {slug: d for slug, d in dropped.items() if d} == {"roman_self_healing_concrete": ["baths of"]}


def test_the_fetch_asks_the_museums_with_the_naming_keywords_only(monkeypatch, tmp_path, wikidata):
    asked = []
    monkeypatch.setattr(fetch, "search", lambda q, **k: [])
    for name in ("search_graded", "find_categories"):
        monkeypatch.setattr(fetch, name, lambda *a, **k: [])
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    monkeypatch.setattr(museum_sources, "search_all", lambda q, kws, sources=None: asked.append(list(kws)) or [])
    spec = pq.structured_spec(dict(EUPALINOS), wikipedia_title="Tunnel of Eupalinos")
    fetch.fetch_topic({"id": "tunnel", "title": "Tunnel of Eupalinos"}, spec, assets_dir=tmp_path)
    assert asked and all(kws == ["eupalinos", "eupalinian"] for kws in asked)


def test_a_spec_without_a_naming_keyword_asks_no_museum(monkeypatch, tmp_path, wikidata):
    asked = []
    monkeypatch.setattr(fetch, "search", lambda q, **k: [])
    for name in ("search_graded", "find_categories"):
        monkeypatch.setattr(fetch, name, lambda *a, **k: [])
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    monkeypatch.setattr(museum_sources, "search_all", lambda q, kws, sources=None: asked.append(list(kws)) or [])
    spec = pq.structured_spec({**EUPALINOS, "keywords": ["tunnel"]}, wikipedia_title="Tunnel of Eupalinos")
    fetch.fetch_topic({"id": "tunnel", "title": "Tunnel of Eupalinos"}, spec, assets_dir=tmp_path)
    assert asked == []   # an empty list would admit every object (museum_sources._names_subject)


# ------------------------------------------------------------------------------- the operator's subject page
def test_the_typed_forms_reach_the_subject_command():
    from src.telegram_commands import help_text, normalise_command
    assert normalise_command("photos", "4 subject Iron pillar of Delhi") == ("photosubject", "4 Iron pillar of Delhi")
    assert normalise_command("photos", "subject 4 Las Médulas") == ("photosubject", "4 Las Médulas")
    assert "/photos 4 subject Page title" in help_text("Pictures and media")
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    assert SCREENS["photosubject"][2] == "imagepick:0" and "photosubject" in NOT_REPLAYABLE
    from src.telegram_bot import SLOW_COMMANDS
    assert "photosubject" in SLOW_COMMANDS   # it asks Wikidata: a job, never the bot's own thread


@pytest.fixture
def host_topic(db, tmp_path, monkeypatch, wikidata):
    """Topic 1 as an approved proposal wrote it before rc87: its display title taken for its page."""
    queries = tmp_path / "image_queries.json"
    spec = pq.structured_spec({"queries": ["The Rust-Proof Iron Pillar of Delhi", "Iron pillar of Delhi"],
                               "keywords": ["rust-proof iron pillar of delhi", "iron", "pillar", "qutb"]},
                              wikipedia_title="The Rust-Proof Iron Pillar of Delhi")
    queries.write_text(json.dumps({"01_topic": spec}), encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    monkeypatch.setattr(config, "TOPICS_DIR", tmp_path)
    from src.control import make_command_handler
    return queries, make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)


def _text(reply):
    return reply[0] if isinstance(reply, tuple) else reply


def test_the_operator_sets_the_page_and_the_card_shows_it(host_topic):
    queries, handler = host_topic
    card, buttons = handler("photos", "1")
    assert "📖 Subject page: The Rust-Proof Iron Pillar of Delhi" in card   # the wrong page, plain to see
    copy = [b["copy_text"]["text"] for row in buttons for b in row if "copy_text" in b]
    assert copy == ["/photos 01_topic subject "]
    reply = _text(handler("photos", "1 subject Iron pillar of Delhi"))
    assert "Subject page set" in reply and "Iron pillar of Delhi" in reply
    spec = json.loads(queries.read_text(encoding="utf-8"))["01_topic"]
    assert spec["wikidata_title"] == "Iron pillar of Delhi" and spec["queries"] == ["Iron pillar of Delhi"]
    assert spec["shot_queries"][0]["query"] == "Iron pillar of Delhi overview"   # the plan drawn again
    assert spec["keywords"] == ["pillar of delhi", "qutb"]   # never "iron" or "pillar" alone (keyword_core: no "iron")
    assert "📖 Subject page: Iron pillar of Delhi" in _text(handler("photos", "1"))


@pytest.mark.parametrize("page", ["Iron Pillar of Delhi's rust", "Mercury"])
def test_a_page_that_names_no_one_item_is_refused_and_nothing_changes(host_topic, page):
    queries, handler = host_topic
    before = queries.read_text(encoding="utf-8")
    reply = _text(handler("photos", f"1 subject {page}"))
    assert "Subject page not set" in reply and "not an exact English Wikipedia page title" in reply
    assert queries.read_text(encoding="utf-8") == before


def test_when_wikidata_does_not_answer_nothing_changes(host_topic, monkeypatch):
    queries, handler = host_topic
    before = queries.read_text(encoding="utf-8")
    monkeypatch.setattr(commons, "_get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503")))
    assert "Try again in a few minutes" in _text(handler("photos", "1 subject Iron pillar of Delhi"))
    assert queries.read_text(encoding="utf-8") == before


def test_a_topic_whose_searches_ship_with_the_release_is_refused(host_topic, monkeypatch):
    queries, handler = host_topic
    monkeypatch.setattr("src.topic_store.shipped_ids", lambda path: {"01_topic"})
    reply = _text(handler("photos", "1 subject Iron pillar of Delhi"))
    assert "come with the release" in reply


def test_the_command_without_a_page_says_how(host_topic):
    _queries, handler = host_topic
    assert "the exact title of the topic's English Wikipedia page" in _text(handler("photos", "1 subject"))


# ------------------------------------------------------------ fix round 1 (review R1): the earlier page leaves fully
def _wrong_page_spec():
    return pq.new_topic_spec({"queries": ["Qutb Minar", "Iron pillar Delhi"],
                              "keywords": ["qutb minar", "iron pillar", "qutb"]},
                             candidates=["Qutb Minar", "Iron pillar Delhi"], places=("Delhi", "Delhi", "India"),
                             city="Delhi")


def _without_the_earlier_page(spec):
    assert spec["wikidata_title"] == "Iron pillar of Delhi" and spec["queries"] == ["Iron pillar of Delhi",
                                                                                    "Iron pillar Delhi"]
    assert "कुतुब मीनार" not in spec["keywords"] and "languages" not in spec
    assert spec["subject_derived"]["names"] == ["Iron pillar of Delhi"]


def test_a_wrong_page_that_is_a_real_item_leaves_with_all_it_put_in(wikidata):
    spec = _wrong_page_spec()
    assert "कुतुब मीनार" in spec["queries"] and "कुतुब मीनार" in spec["keywords"] and spec["languages"] == ["hi"]
    fixed = pq.with_subject_page(spec, "Iron pillar of Delhi", pq.subject_names("Iron pillar of Delhi"),
                                 places=("Delhi", "Delhi", "India"), city="Delhi")
    _without_the_earlier_page(fixed)
    assert fixed["keywords"] == ["pillar of delhi", "iron pillar", "qutb"]   # the proposal's own stay


def test_a_spec_without_the_record_reads_the_earlier_page_from_wikidata(wikidata):
    spec = {k: v for k, v in _wrong_page_spec().items() if k != "subject_derived"}   # written before the record
    fixed = pq.with_subject_page(spec, "Iron pillar of Delhi", pq.subject_names("Iron pillar of Delhi"),
                                 places=("Delhi", "Delhi", "India"), city="Delhi",
                                 previous=pq.subject_names("Qutb Minar"))
    _without_the_earlier_page(fixed)


def test_the_operator_command_asks_the_earlier_pages_names_for_an_older_spec(db, tmp_path, monkeypatch, wikidata):
    queries = tmp_path / "image_queries.json"
    spec = {k: v for k, v in _wrong_page_spec().items() if k != "subject_derived"}
    queries.write_text(json.dumps({"01_topic": spec}), encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    monkeypatch.setattr(config, "TOPICS_DIR", tmp_path)
    from src.control import make_command_handler
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)
    wikidata.clear()
    assert "Subject page set" in _text(handler("photos", "1 subject iron pillar of delhi"))
    assert [c["titles"] for c in wikidata] == ["iron pillar of delhi", "Qutb Minar"]
    stored = json.loads(queries.read_text(encoding="utf-8"))["01_topic"]
    assert stored["wikidata_title"] == "Iron pillar of Delhi"   # as Wikipedia writes it, not as typed
    assert "कुतुब मीनार" not in stored["queries"] + stored["keywords"] and "languages" not in stored
