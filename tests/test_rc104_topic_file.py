"""rc104: a file sent to the bot adds topics too, and corrects a topic's place, site, theme and hashtags
(src/topic_updates.py)."""
import json

import pytest

from src import photo_queries, topic_store, topic_updates as tu
from src.operator_jobs import Refusal
from src.topic_policy import UNASSESSED, UNCLASSIFIED
from tests import test_rc103_topic_facts as rc103
from tests.test_rc103_topic_facts import FACTS, RECORD, codes, send, topic

desk = rc103.desk   # the desk of rc103: three waiting topics and the bot's handler

NEW = {
    "title": "Spirit of St. Louis",
    "sources": [{"title": "Wikipedia: Spirit of St. Louis", "url": "https://en.wikipedia.org/wiki/Spirit_of_St._Louis"},
                {"title": "Air and Space Museum: Ryan NYP", "url": "https://airandspace.example.org/ryan-nyp"}],
}
FULL = {
    **NEW, "hook": "Why did a pilot fly 33 hours without a front window?", "key_facts": [
        f"The aircraft carried {n}00 litres in tank {n}." for n in range(1, 7)],
    "sensitivity": [], "region_group": "North America", "sub_theme": "Aviation",
    "hashtags": ["#aviation", "#history"], "unesco_id": None, "picture_words": ["Ryan NYP"],
    "location": {"name": "National Air and Space Museum", "city": "Washington", "country": "United States",
                 "latitude": 38.888, "longitude": -77.02},
}


@pytest.fixture
def files(desk, monkeypatch):
    """The desk of rc103 with a picture search that asks nobody: Wikidata's answer is `desk.names`."""
    desk.names, desk.asked = {"qid": "Q1", "label": "", "native": [], "parts": []}, []
    monkeypatch.setattr(photo_queries, "subject_names", lambda page: desk.asked.append(page) or dict(desk.names))
    monkeypatch.setattr(photo_queries, "subject_page", lambda pages: (
        desk.asked.append(list(pages)) or (list(pages)[0], dict(desk.names))))
    return desk


def searches(db):
    return topic_store.read_queries(db.topic_bank_file.with_name(tu.QUERIES_NAME))


def refusal(db, records):
    with pytest.raises(Refusal) as said:
        send(db, records)
    return str(said.value)


# ------------------------------------------------------------------ the way through the chat
def test_a_file_adds_a_topic_after_it_was_shown_and_undo_takes_it_out(files):
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    text, rows = files.handle("v2.facts", token)
    assert "Topics from your file" in text and "<b>New: 1 topic</b>" in text and "<b>Changed: 1 topic</b>" in text
    assert "🆕 <b>Spirit of St. Louis</b>: en.wikipedia.org, no World Heritage site, care not assessed" in text
    assert [b["text"] for row in rows for b in row if b["callback_data"].startswith("v2.factsok")] == [
        "✅ Add 1, change 1"]
    page, _ = files.handle("v2.facts", f"{token}:1")
    assert "Spirit of St. Louis</b> (new)" in page and "➕ Wikipedia: Spirit of St. Louis (en.wikipedia.org)" in page
    assert "➕ World Heritage site: none" in page
    assert topic(files, "spirit_of_st_louis") is None and not files.asked      # looking adds and asks nothing
    text, rows = files.handle("v2.factsok", token)
    assert "<b>New: 1 topic</b>" in text and "<b>Changed: 1 topic</b>" in text and "proven its pictures" in text
    new = topic(files, "spirit_of_st_louis")                                    # opened again, as after a restart
    assert new["status"] == "queued" and new["title"] == "Spirit of St. Louis" and new["sources"] == NEW["sources"]
    assert new["sensitivity"] == [UNASSESSED] and new["region_group"] == UNCLASSIFIED and new["key_facts"] == []
    assert new["location"] == {"name": "Spirit of St. Louis", "country": "Global", "latitude": 0.0, "longitude": 0.0,
                               "unesco_id": None}
    assert new["sub_theme"] == "" and new["hashtags"] == ["#spiritofstlouis", "#history", "#relicandriddle"]
    assert new["added"]["by"] == "operator" and "file" in new["added"]["via"]
    assert files.asked == ["Spirit of St. Louis"]
    assert searches(files)["spirit_of_st_louis"]["wikidata_title"] == "Spirit of St. Louis"
    text, _ = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and "Put back: 1 topic" in text
    assert topic(files, "spirit_of_st_louis") is None and "spirit_of_st_louis" not in searches(files)
    assert topic(files)["key_facts"] == ["Old and wrong."]
    assert "spirit_of_st_louis" not in files.topic_bank_file.read_text(encoding="utf-8")


def test_a_new_topic_starts_with_what_its_record_says(files):
    files.handle("v2.factsok", send(files, {"spirit_of_st_louis": FULL}))
    new = topic(files, "spirit_of_st_louis")
    assert {f: new[f] for f in ("hook", "key_facts", "sensitivity", "region_group", "sub_theme", "hashtags")} == {
        f: FULL[f] for f in ("hook", "key_facts", "sensitivity", "region_group", "sub_theme", "hashtags")}
    assert new["location"] == {**FULL["location"], "unesco_id": None}
    spec = searches(files)["spirit_of_st_louis"]
    assert "Ryan NYP" in spec["queries"] and spec["wikidata_title"] == "Spirit of St. Louis"


def test_a_page_of_the_list_as_first_source_names_the_site_and_nothing_else_does(files):
    listed = {"title": "The Town on the Sandbank", "picture_words": ["Saint-Louis, Senegal"], "sources": [
        {"title": "UNESCO World Heritage List: Island of Saint-Louis", "url": "https://whc.unesco.org/en/list/956"}]}
    files.handle("v2.factsok", send(files, {"town_on_the_sandbank": listed, "island_of_saint_louis": {
        **NEW, "title": "Island of Saint-Louis"}}))
    assert topic(files, "town_on_the_sandbank")["location"]["unesco_id"] == 956
    assert topic(files, "town_on_the_sandbank")["sub_theme"] == "World Heritage Sites"
    assert topic(files, "island_of_saint_louis")["location"]["unesco_id"] is None      # no site from a title
    assert files.asked[0] == ["Saint-Louis, Senegal"]                                   # no Wikipedia page: its words


def test_an_added_topic_waits_at_the_gate_of_every_topic(files, tmp_path):
    from src import topic_intake
    files.handle("v2.factsok", send(files, {"spirit_of_st_louis": FULL}))
    state = topic_intake.state(files.get_topic_by_id("spirit_of_st_louis"), tmp_path / "assets")
    assert not state.ready and not state.pictures_ready      # six facts in its record prove nothing: the bot does


# ------------------------------------------------------------------ the rules of an add
def test_a_title_too_close_to_another_topics_is_refused_and_the_others_are_added(files):
    token = send(files, {"salt_lake_the": {**NEW, "title": "The Salt Lake"}, "spirit_of_st_louis": NEW,
                         "spirit_again": {**NEW, "title": "The Spirit of St. Louis"}})
    text, _ = files.handle("v2.facts", token)
    assert "3 topics refused" in text and "too close to another topic&#x27;s: The Salt Lake" in text
    assert "too close to another topic&#x27;s: Spirit of St. Louis" in text      # two of one file: neither is taken
    assert "too close to another topic&#x27;s: The Spirit of St. Louis" in text and "<b>New: 0 topics</b>" in text
    text, _ = files.handle("v2.facts", send(files, {"spirit_of_st_louis": NEW, "rope_walk": {
        **NEW, "title": "The Rope Walk of Chatham"}}))
    assert "<b>New: 2 topics</b>" in text


def test_words_that_need_care_refuse_a_topic_said_to_need_none(files):
    grim = {**FULL, "key_facts": [*FULL["key_facts"], "In 1650 the town was slaughtered."]}
    rows = tu.plan(files, tu.parse(json.dumps({"a_grim_one": grim, "b_grim_one": {
        k: v for k, v in grim.items() if k != "sensitivity"} | {"title": "Another Flight"}}).encode()))
    assert "speak of deaths" in "; ".join(rows[0]["why"])
    assert not rows[1]["why"] and rows[1]["topic"]["sensitivity"] == [UNASSESSED]    # not assessed: it counts as one


@pytest.mark.parametrize(("change", "said"), [
    ({"hook": "The aircraft."}, "first sentence"),
    ({"key_facts": FACTS[:5]}, "it has 5 facts and needs 6"),
    ({"sources": [{"title": "Page", "url": "http://museum.example.org/"}], "picture_words": ["x"]}, "not a public"),
    ({"sensitivity": [UNASSESSED]}, "must be decided"),
    ({"region_group": "unclassified"}, "the region is missing"),
])
def test_a_new_topic_that_breaks_a_rule_is_refused_alone(files, change, said):
    token = send(files, {"spirit_of_st_louis": {**FULL, **change}, "rope_walk": {
        **NEW, "title": "The Rope Walk of Chatham"}})
    text, _ = files.handle("v2.facts", token)
    assert said in text and "1 topic refused" in text and "<b>New: 1 topic</b>" in text
    files.handle("v2.factsok", token)
    assert topic(files, "spirit_of_st_louis") is None and topic(files, "rope_walk")


@pytest.mark.parametrize(("topic_id", "change", "said"), [
    ("spirit_of_st_louis", {"sources": None}, "Sources: each needs"),
    ("spirit_of_st_louis", {"sources": []}, "the subject's page as its first source"),
    ("spirit_of_st_louis", {"answer": "x"}, "unknown field: answer"),
    ("spirit_of_st_louis", {"title": 5}, "Title: it must be a text"),
    ("spirit_of_st_louis", {"location": {"lat": 1}}, "Place: it holds"),
    ("spirit_of_st_louis", {"location": {"latitude": 91, "longitude": 0}}, "latitude (-90 to 90)"),
    ("spirit_of_st_louis", {"location": {"latitude": 10}}, "come together"),
    ("spirit_of_st_louis", {"unesco_id": "956"}, "its number on the list, or null"),
    ("spirit_of_st_louis", {"unesco_id": True}, "its number on the list, or null"),
    ("spirit_of_st_louis", {"hashtags": ["no hash"]}, "Hashtags: at most"),
    ("spirit_of_st_louis", {"picture_words": []}, "Picture words: 1 to 8"),
    ("spirit_of_st_louis", {"sources": [{"title": "Museum", "url": "https://museum.example.org/x"}]},
     "needs picture_words"),
    ("Spirit of St. Louis", {}, "its ID must be small letters"),
    ("../spirit", {}, "its ID must be small letters"),
    ("s" * 51, {}, "its ID must be small letters"),
])
def test_a_new_record_that_cannot_be_read_refuses_the_whole_file(files, topic_id, change, said):
    why = refusal(files, {"tower": RECORD, topic_id: {**NEW, **change}})
    assert said in why and "Nothing of the file was used" in why
    assert topic(files)["key_facts"] == ["Old and wrong."]


def test_one_file_adds_forty_topics_at_most(files):
    def many(n):
        return {f"new_topic_{i}": {**NEW, "title": f"Subject {chr(65 + i // 26)}{chr(65 + i % 26)} alone"}
                for i in range(n)}
    assert "At most 40 new topics in one file; this one has 41" in refusal(files, many(41))
    assert len(files.handle("v2.facts", send(files, many(40)))[0]) < 4096


def test_an_unknown_id_without_a_title_is_still_a_wrong_id(files):
    rows = tu.plan(files, tu.parse(json.dumps({"nowhere": RECORD}).encode()))
    assert rows[0]["why"] == ["no topic has this ID"] and not rows[0].get("new")


def test_an_id_a_topic_had_before_is_not_taken_again(files):
    with files._conn() as conn:
        conn.execute("INSERT INTO topics (id, title, status, times_published) VALUES ('old_one', 'Old', 'archived', 2)")
    rows = tu.plan(files, tu.parse(json.dumps({"old_one": NEW}).encode()))
    assert rows[0]["why"] == ["a topic had this ID before"]


def test_a_topic_that_came_since_the_file_was_shown_is_not_added_twice(files):
    first, second = send(files, {"spirit_of_st_louis": NEW}), send(files, {"spirit_two": NEW})
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", first)[0]
    text, _ = files.handle("v2.factsok", second)
    assert "Nothing was changed" in text and "too close to another topic&#x27;s" in text
    assert topic(files, "spirit_two") is None


# ------------------------------------------------------------------ undo
def test_undo_leaves_an_added_topic_that_was_touched_since(files):
    token = send(files, {"spirit_of_st_louis": NEW, "rope_walk": {**NEW, "title": "The Rope Walk of Chatham"},
                         "third_one": {**NEW, "title": "A Lighthouse Lens"}})
    files.handle("v2.factsok", token)
    files.create_run("r1", "spirit_of_st_louis")
    files.update_run("r1", "failed")
    files.handle("v2.factsok", send(files, {"rope_walk": {"region_group": "Europe"}}))
    text, _ = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and "was started" in text and "changed since" in text
    assert topic(files, "spirit_of_st_louis") and topic(files, "rope_walk") and topic(files, "third_one") is None
    with pytest.raises(Refusal, match="undone already"):
        files.handle("v2.factsundo", token)


def test_a_second_tap_adds_nothing_more(files):
    files.handle("v2.factsok", token := send(files, {"spirit_of_st_louis": NEW}))
    text, rows = files.handle("v2.factsok", token)
    assert "Added or changed already: 1 topic" in text and f"v2.factsundo:{token}" in codes(rows)
    bank = json.loads(files.topic_bank_file.read_text(encoding="utf-8"))
    assert [t["id"] for t in bank["topics"]].count("spirit_of_st_louis") == 1


def test_a_database_error_adds_nothing_and_the_button_works_again(files, monkeypatch):
    import sqlite3
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    before = json.loads(files.topic_bank_file.read_text(encoding="utf-8"))["topics"]

    def seed():
        raise sqlite3.OperationalError("database is locked")
    with monkeypatch.context() as locked, pytest.raises(Refusal, match="Nothing was changed"):
        locked.setattr(files, "_seed_topics_from_json", seed)
        files.handle("v2.factsok", token)
    assert json.loads(files.topic_bank_file.read_text(encoding="utf-8"))["topics"] == before
    assert "spirit_of_st_louis" not in searches(files)
    assert topic(files, "spirit_of_st_louis") is None and not topic_store.updates(files.topic_bank_file)
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", token)[0]


def test_a_topic_whose_pictures_cannot_be_searched_is_left_and_says_so(files, monkeypatch):
    def none(*a, **k):
        raise ValueError("A photo search plan needs a named subject")
    monkeypatch.setattr(photo_queries, "new_topic_spec", none)
    text, _ = files.handle("v2.factsok", send(files, {"spirit_of_st_louis": NEW}))
    assert "Nothing was changed" in text and "its pictures cannot be searched" in text


# ------------------------------------------------------------------ a waiting topic's place, site, theme, hashtags
@pytest.fixture
def cuba(files):
    """The topic production took for a coffee landscape (rc104), as /add left it."""
    bank = json.loads(files.topic_bank_file.read_text(encoding="utf-8"))
    bank["topics"][0].update(
        title="The U-2 Photographs of Cuba, 1962", sub_theme="Historical Curiosities & Ancient Marvels",
        hashtags=["#theu2photographs", "#ancienthistory", "#archaeology", "#relicandriddle"],
        location={"name": "The U-2 Photographs of Cuba, 1962", "country": "Cuba", "latitude": 0.0, "longitude": 0.0})
    files.topic_bank_file.write_text(json.dumps(bank), encoding="utf-8")
    files._seed_topics_from_json()
    return files


FIX = {"unesco_id": None, "sub_theme": "Cold War", "hashtags": ["#coldwar", "#history", "#relicandriddle"],
       "location": {"name": "San Cristóbal", "city": "San Cristóbal", "latitude": 22.71, "longitude": -83.05}}


def test_a_record_corrects_the_place_the_site_the_theme_and_the_hashtags(cuba):
    token = send(cuba, {"tower": FIX})
    page, _ = cuba.handle("v2.facts", f"{token}:1")
    assert "<b>Place</b>" in page and "➕ World Heritage site: none" in page and "➕ name: San Cristóbal" in page
    assert "➖ Historical Curiosities &amp; Ancient Marvels" in page and "➖ #archaeology" in page
    assert "researched again" in cuba.handle("v2.factsok", token)[0]
    now = topic(cuba)
    assert now["location"] == {"name": "San Cristóbal", "city": "San Cristóbal", "country": "Cuba",
                               "latitude": 22.71, "longitude": -83.05, "unesco_id": None}
    assert now["sub_theme"] == "Cold War" and now["hashtags"] == FIX["hashtags"]
    assert now[topic_store.STAMP]                               # a sheet built with the wrong site is outdated
    cuba.handle("v2.factsundo", token)
    back = topic(cuba)
    assert "unesco_id" not in back["location"] and back["location"]["country"] == "Cuba"
    assert back["sub_theme"].startswith("Historical") and "#archaeology" in back["hashtags"]


def test_the_corrected_site_is_what_research_reads(cuba, tmp_path):
    from src.unesco import UNESCOEngine
    from tests.test_rc104_add import write_list
    engine = UNESCOEngine(write_list(tmp_path / "list" / "sites.xml"))
    cuba.handle("v2.factsok", send(cuba, {"tower": {"unesco_id": 1008}}))
    assert engine.match_topic(topic(cuba)).id_number == 1008
    cuba.handle("v2.factsok", send(cuba, {"tower": {"unesco_id": None}}))
    assert engine.match_topic(topic(cuba)) is None and topic(cuba)["location"]["unesco_id"] is None


def test_a_number_the_list_does_not_have_is_refused(cuba, monkeypatch):
    from src import unesco
    from tests.test_rc104_add import write_list
    assert not tu.plan(cuba, {"tower": {"unesco_id": 4242}})[0]["why"]          # no list on this computer: taken
    write_list(unesco.CACHE_FILE)
    assert tu.plan(cuba, {"tower": {"unesco_id": 4242}})[0]["why"] == ["no World Heritage site has the number 4242"]
    assert not tu.plan(cuba, {"tower": {"unesco_id": 956}})[0]["why"]


@pytest.mark.parametrize(("change", "said"), [
    ({"picture_words": ["U-2"]}, "picture words come with a new topic only"),
    ({"location": []}, "Place: it holds"), ({"location": {"name": ""}}, "Place: its name"),
    ({"hashtags": ["#a"] * 13}, "Hashtags: at most 12"), ({"hashtags": "#a"}, "Hashtags: it must be a list"),
    ({"sub_theme": 5}, "Theme: it must be a text"), ({"unesco_id": 0}, "its number on the list"),
])
def test_a_correction_that_cannot_be_read_is_refused_and_says_why(cuba, change, said):
    assert said in "; ".join(tu.plan(cuba, {"tower": change})[0]["why"])


def test_an_empty_theme_takes_a_wrong_one_away(cuba):
    cuba.handle("v2.factsok", send(cuba, {"tower": {"sub_theme": ""}}))
    assert topic(cuba)["sub_theme"] == ""


def test_the_earlier_version_skips_an_entry_it_cannot_read_and_this_one_reads_it(cuba):
    cuba.handle("v2.factsok", send(cuba, {"tower": FIX}))
    held = topic_store.stored_updates(cuba.topic_bank_file)["tower"]
    assert topic_store._readable(held) and isinstance(held["new"]["location"], dict)
    assert not topic_store._readable({**held, "new": {"location": "Cuba"}})
    assert not topic_store._readable({**held, "new": {"hashtags": [5]}})
