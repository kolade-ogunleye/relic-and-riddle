"""rc104: a file sent to the bot adds topics too, and corrects a topic's place, site, theme and hashtags
(src/topic_updates.py)."""
import json
import threading
from pathlib import Path

import pytest

from src import control, operator_jobs, photo_queries, topic_store, topic_updates as tu
from src.operator_jobs import JobCancelled, Refusal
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


def raises(error):
    def fail(*a, **k):
        raise error
    return fail


def state(db):
    """Every byte the topics are kept in, and their rows in the database."""
    bank = db.topic_bank_file
    kept = (bank, bank.with_name(tu.QUERIES_NAME), bank.with_name(topic_store.UPDATES_FILE),
            bank.with_suffix(".transaction.json"))
    with db._conn() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT id, title, hook, location_json, key_facts_json, hashtags_json, editorial_json, status "
            "FROM topics ORDER BY id")]
    return {p.name: p.read_bytes() if p.is_file() else None for p in kept}, rows


def others(n, **fields):
    """n new topics whose titles are not close to each other's."""
    names = ["The Rope Walk of Chatham", "A Lighthouse Lens", "The Glass Harmonica", "Iron Lung", "A Diving Bell",
             "The Orrery of Derby"]
    return {f"new_topic_{i}": {**NEW, "title": names[i], **fields} for i in range(n)}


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
    text, rows = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and "was started" in text and "changed since" in text
    assert topic(files, "spirit_of_st_louis") and topic(files, "rope_walk") and topic(files, "third_one") is None
    assert f"v2.factsundo:{token}" in codes(rows)                  # the two that were left can be tried again
    text, _ = files.handle("v2.factsundo", token)
    assert "Out of the queue again" not in text and "was started" in text and "third_one" not in text


def test_an_undo_that_left_a_topic_for_a_minute_can_be_tried_again(files):
    """Review of rc104: the first Undo used the button up, so "try again in a minute" could never be done."""
    from src import publication_lock
    token = send(files, {"spirit_of_st_louis": NEW, **others(1)})
    files.handle("v2.factsok", token)
    with publication_lock.publication_lock(files.db_path, "topic-images:new_topic_0"):      # its pictures are fetched
        text, rows = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and "try again in a minute" in text
    assert topic(files, "spirit_of_st_louis") is None and topic(files, "new_topic_0")
    assert [b["text"] for row in rows for b in row if b["callback_data"] == f"v2.factsundo:{token}"] == [
        "↩️ Try the rest again"]
    text, rows = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and topic(files, "new_topic_0") is None
    assert f"v2.factsundo:{token}" not in codes(rows)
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

    def seed(**kwargs):
        raise sqlite3.OperationalError("database is locked")
    with monkeypatch.context() as locked, pytest.raises(Refusal, match="Nothing was changed"):
        locked.setattr(files, "_seed_topics_from_json", seed)
        files.handle("v2.factsok", token)
    assert json.loads(files.topic_bank_file.read_text(encoding="utf-8"))["topics"] == before
    assert "spirit_of_st_louis" not in searches(files)
    assert topic(files, "spirit_of_st_louis") is None and not topic_store.updates(files.topic_bank_file)
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", token)[0]


# ------------------------------------------------------------------ all or none (review of rc104, finding 1)
@pytest.mark.parametrize("error", [OSError("no space left on device"), PermissionError("the file is in use")])
def test_changed_records_that_cannot_be_written_add_nothing_and_the_button_works_again(files, monkeypatch, error):
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    before = state(files)
    with monkeypatch.context() as broken, pytest.raises(Refusal, match="Nothing was changed"):
        broken.setattr(topic_store, "write_updates", raises(error))
        files.handle("v2.factsok", token)
    assert state(files) == before                       # rc104 as built: the new topic stood in the bank file
    assert topic(files, "spirit_of_st_louis") is None and "spirit_of_st_louis" not in searches(files)
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", token)[0]
    assert topic(files, "spirit_of_st_louis")["status"] == "queued"


@pytest.mark.parametrize("error", [OSError("no space left on device"), PermissionError("the file is in use")])
def test_a_bank_that_cannot_be_written_after_its_searches_adds_nothing_now_or_at_the_next_start(
        files, monkeypatch, error):
    """The second write of the commit: the searches are written, then the bank is refused. Nothing may stay, and
    no journal that would add the topic when the bank is opened next."""
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    before, write = state(files), topic_store.host_state.write_json

    def refused(path, value, **how):
        if Path(path).name == files.topic_bank_file.name:
            raise error
        return write(path, value, **how)
    with monkeypatch.context() as broken, pytest.raises(Refusal, match="Nothing was changed"):
        broken.setattr(topic_store.host_state, "write_json", refused)
        files.handle("v2.factsok", token)
    assert state(files) == before
    with topic_store.transaction(files.topic_bank_file):          # the next start: nothing is left to finish
        pass
    files._seed_topics_from_json()
    assert state(files) == before and topic(files, "spirit_of_st_louis") is None
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", token)[0]


def test_a_commit_that_fails_outright_adds_nothing_and_the_button_works_again(files, monkeypatch):
    token = send(files, {"spirit_of_st_louis": NEW})
    before = state(files)
    with monkeypatch.context() as broken, pytest.raises(Refusal, match="Nothing was changed"):
        broken.setattr(topic_store, "commit", raises(PermissionError("the folder is read-only")))
        files.handle("v2.factsok", token)
    assert state(files) == before
    assert "<b>New: 1 topic</b>" in files.handle("v2.factsok", token)[0]


@pytest.mark.parametrize("broken_write", ["write_updates", "commit"])
def test_an_undo_the_computer_does_not_take_undoes_nothing_and_its_button_works_again(
        files, monkeypatch, broken_write):
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    files.handle("v2.factsok", token)
    before = state(files)
    with monkeypatch.context() as broken, pytest.raises(Refusal, match="Nothing was changed"):
        broken.setattr(topic_store, broken_write, raises(OSError("no space left on device")))
        files.handle("v2.factsundo", token)
    assert state(files) == before and topic(files, "spirit_of_st_louis") and topic(files)["key_facts"] == FACTS
    text, _ = files.handle("v2.factsundo", token)
    assert "Out of the queue again: 1 topic" in text and "Put back: 1 topic" in text


# ------------------------------------------------------------------ adding is a job (review of rc104, finding 2)
def test_the_bots_button_starts_a_job_and_writes_and_asks_nothing_itself(files):
    started = []
    handle = control.make_command_handler(files, lambda: None, lambda *a: "", run_actions={
        "v2.factsok": lambda token, new: started.append((token, new))})
    token = send(files, {"spirit_of_st_louis": NEW, **others(2), "tower": RECORD})
    before = state(files)
    assert handle("v2.factsok", token) is None                    # the job draws its own card
    assert started == [(token, 3)] and not files.asked and state(files) == before
    text, rows = tu.job(files, token)                             # what the job then does
    assert "<b>New: 3 topics</b>" in text and "<b>Changed: 1 topic</b>" in text
    assert f"v2.factsundo:{token}" in codes(rows) and codes(rows)[-1] == "cdash:"
    assert started == [(token, 3)] and "already" in handle("v2.factsok", token)[0]      # a second tap starts none


def test_a_file_that_adds_nothing_asks_nobody_and_is_used_at_once(files):
    handle = control.make_command_handler(files, lambda: None, lambda *a: "", run_actions={
        "v2.factsok": lambda *a: pytest.fail("a job was started for a file without new topics")})
    text, _ = handle("v2.factsok", send(files, {"tower": RECORD}))
    assert "<b>Changed: 1 topic</b>" in text and not files.asked


def test_the_job_is_named_and_one_runs_at_a_time():
    from pathlib import Path as P

    from src import job_names
    assert job_names.KINDS[tu.RESOURCE] == job_names.GIVEN and ":" not in tu.RESOURCE      # one resource: one job
    main = (P(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert main.count('"v2.factsok": _topic_file_adds(') == 2      # both of the bot's handlers start it as a job
    assert "resource=topic_updates.RESOURCE" in main and "topic_updates.JOB_TITLE" in main


def test_after_the_first_answer_that_is_none_wikidata_is_asked_no_more(files):
    files.names = {"unchecked": "Wikidata did not answer for 'Spirit of St. Louis' (ConnectionError)"}
    text, _ = files.handle("v2.factsok", send(files, {"spirit_of_st_louis": NEW, **others(4)}))
    assert files.asked == ["Spirit of St. Louis"]                  # rc104 as built: five times, each up to minutes
    assert "<b>New: 5 topics</b>" in text and "5 of them were added with their names not checked" in text
    kept = searches(files)
    assert "did not answer" in kept["spirit_of_st_louis"]["names_unchecked"]
    for topic_id in others(4):                                     # as one whose own lookup failed
        assert kept[topic_id]["names_unchecked"].startswith("Wikidata was not asked: it had not answered")
        assert kept[topic_id]["wikidata_title"] == "Spirit of St. Louis" and topic(files, topic_id)


def test_a_topic_without_a_wikipedia_page_that_is_not_asked_for_takes_its_first_picture_word(files):
    files.names = {"unchecked": "no answer"}
    museum = {"title": "A Diving Bell", "picture_words": ["Halley diving bell", "diving bell"], "sources": [
        {"title": "Museum: the bell", "url": "https://museum.example.org/bell"}]}
    files.handle("v2.factsok", send(files, {"spirit_of_st_louis": NEW, "diving_bell": museum}))
    assert files.asked == ["Spirit of St. Louis"]
    spec = searches(files)["diving_bell"]
    assert spec["wikidata_title"] == "Halley diving bell" and spec["names_unchecked"].startswith("Wikidata was not")


def test_the_names_of_one_file_have_a_time_and_the_rest_is_added_unchecked(files, monkeypatch):
    clock = iter([0.0, 10.0, 100.0, 250.0])                        # the start, then before each of three topics
    monkeypatch.setattr(tu, "_clock", lambda: next(clock))
    adds, unsearched, unchecked = tu.searches(tu.plan(files, {"spirit_of_st_louis": NEW, **others(3)}))
    assert tu.NAMES_SECONDS == 240 and len(files.asked) == 2 and not unsearched     # asked at 10 s and at 100 s
    assert unchecked == ["new_topic_1", "new_topic_2"] and len(adds) == 4
    assert adds["new_topic_2"][1]["names_unchecked"] == "Wikidata was not asked: the time for a file's names ran out"
    assert "names_unchecked" not in adds["new_topic_0"][1]


def test_one_answer_says_how_many_names_were_not_checked(files):
    files.names = {"unchecked": "no answer"}
    text, _ = files.handle("v2.factsok", send(files, {"spirit_of_st_louis": NEW}))
    assert "1 of them was added with its names not checked" in text


def test_a_429_from_wikidata_is_the_last_request_of_the_file(desk, monkeypatch):
    """Nothing patched but the network: one request, no waiting out, no second subject asked."""
    from src import commons
    sent, slept = [], []

    class Refused:
        status_code, headers, text = 429, {"Retry-After": "5", "Content-Type": "text/html"}, ""

        def close(self):
            pass
    monkeypatch.setattr(commons.requests, "get", lambda url, **k: sent.append(url) or Refused())
    monkeypatch.setattr(commons.time, "sleep", slept.append)
    text, _ = desk.handle("v2.factsok", send(desk, {"spirit_of_st_louis": NEW, **others(3)}))
    assert len(sent) == 1 and "wikidata.org" in sent[0] and sum(slept) <= 1.0      # the pause before a request only
    assert "<b>New: 4 topics</b>" in text and "4 of them were added with their names not checked" in text
    assert "www.wikidata.org" in commons.held_hosts()               # and nobody else asks it for now
    assert photo_queries._names_wait.get() == photo_queries.NAMES_WAIT             # /add waits as before


def test_cancel_stops_before_the_next_subject_and_nothing_was_written(files, monkeypatch):
    token, stop = send(files, {"spirit_of_st_louis": NEW, **others(3), "tower": RECORD}), threading.Event()
    before = state(files)
    monkeypatch.setattr(photo_queries, "subject_names", lambda page: files.asked.append(page) or stop.set() or {
        "qid": "Q1", "label": "", "native": [], "parts": []})
    with pytest.raises(JobCancelled), operator_jobs.cancellable(stop):
        tu.job(files, token)
    assert len(files.asked) == 1 and state(files) == before
    text, _ = tu.job(files, token)                                 # the file's button still works
    assert "<b>New: 4 topics</b>" in text and "<b>Changed: 1 topic</b>" in text


def test_a_cancel_that_comes_during_the_write_takes_the_topics_out_again(files, monkeypatch):
    token, stop, seed = send(files, {"spirit_of_st_louis": NEW}), threading.Event(), files._seed_topics_from_json
    monkeypatch.setattr(files, "_seed_topics_from_json", lambda **kw: stop.set() or seed(**kw))  # tapped while writing
    with pytest.raises(JobCancelled), operator_jobs.cancellable(stop):
        tu.job(files, token)
    assert topic(files, "spirit_of_st_louis") is None and "spirit_of_st_louis" not in searches(files)


def test_a_job_whose_write_the_computer_did_not_take_shows_the_way_back_to_the_file(files, monkeypatch):
    token = send(files, {"spirit_of_st_louis": NEW})
    with monkeypatch.context() as broken:
        broken.setattr(topic_store, "write_updates", raises(OSError("no space left on device")))
        text, rows = tu.job(files, token)
    assert "Nothing was changed" in text and f"v2.facts:{token}" in codes(rows)
    assert "<b>New: 1 topic</b>" in tu.job(files, token)[0]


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
    assert topic_store.readable_entry(held) and isinstance(held["new"]["location"], dict)
    assert not topic_store.readable_entry({**held, "new": {"location": "Cuba"}})
    assert not topic_store.readable_entry({**held, "new": {"hashtags": [5]}})


# ------------------------------------------------------------------ the List's own page, care, IDs, hashtags, words
LISTED = {"title": "The Town on the Sandbank", "picture_words": ["Saint-Louis, Senegal"], "sources": [
    {"title": "UNESCO World Heritage List: Island of Saint-Louis", "url": "https://whc.unesco.org/en/list/956"}]}


def test_a_page_of_the_list_with_a_number_the_list_does_not_have_refuses_its_record(files):
    from src import unesco
    from tests.test_rc104_add import write_list
    write_list(unesco.CACHE_FILE)
    wrong = {**LISTED, "sources": [{"title": "UNESCO World Heritage List: a site",
                                    "url": "https://whc.unesco.org/en/list/99999"}]}
    token = send(files, {"town_on_the_sandbank": wrong, "spirit_of_st_louis": NEW})
    text, _ = files.handle("v2.facts", token)
    assert "1 topic refused" in text and "<b>New: 1 topic</b>" in text
    assert "page number 99999, and no site has that number" in text and "World Heritage site #99999" not in text
    files.handle("v2.factsok", token)
    assert topic(files, "town_on_the_sandbank") is None and topic(files, "spirit_of_st_louis")


def test_a_topic_added_with_its_site_starts_in_the_sites_country_as_with_add(files):
    from src import unesco
    from tests.test_rc104_add import write_list
    write_list(unesco.CACHE_FILE)
    placed = {**NEW, "title": "The Stone Birds", "unesco_id": 364, "location": {"name": "The Hill Complex"}}
    files.handle("v2.factsok", send(files, {"town_on_the_sandbank": LISTED, "stone_birds": placed, "own_country": {
        **NEW, "title": "A Lighthouse Lens", "unesco_id": 274, "location": {"country": "Bolivia"}}}))
    assert topic(files, "town_on_the_sandbank")["location"] == {
        "name": "The Town on the Sandbank", "country": "Senegal", "latitude": 0.0, "longitude": 0.0, "unesco_id": 956}
    assert topic(files, "stone_birds")["location"] == {
        "name": "The Hill Complex", "country": "Zimbabwe", "latitude": 0.0, "longitude": 0.0, "unesco_id": 364}
    assert topic(files, "own_country")["location"]["country"] == "Bolivia"          # the record's own place stands


def test_the_place_on_the_map_comes_from_the_list_when_it_gives_one():
    from types import SimpleNamespace
    site = SimpleNamespace(states="Senegal", latitude=16.0278, longitude=-16.5044)
    assert tu._start("town", LISTED, {956: site})["location"] == {
        "name": "The Town on the Sandbank", "country": "Senegal", "latitude": 16.0278, "longitude": -16.5044,
        "unesco_id": 956}


def test_a_new_topic_always_says_how_its_care_stands(files):
    token = send(files, {"none_said": {**NEW, "sensitivity": []}, "not_said": others(1)["new_topic_0"],
                         "some_said": {**NEW, "title": "A Lighthouse Lens", "sensitivity": ["A wreck with deaths"]}})
    text, _ = files.handle("v2.facts", token)
    assert "no World Heritage site. Reasons for care: none (the file says so)" in text
    assert "The Rope Walk of Chatham</b>: en.wikipedia.org, no World Heritage site, care not assessed" in text
    assert "no World Heritage site. Reasons for care: A wreck with deaths" in text
    pages = [files.handle("v2.facts", f"{token}:{n}")[0] for n in (1, 2, 3)]
    assert "<b>Reasons for care</b>\n➕ none (the file says so)" in pages[0]
    assert "<b>Reasons for care</b>\n⚠️ care not assessed" in pages[1] and "pending" not in pages[1]
    assert "<b>Reasons for care</b>\n➕ A wreck with deaths" in pages[2]


@pytest.mark.parametrize("topic_id", ["con", "nul", "aux", "prn", "com1", "com9", "lpt1", "lpt9"])
def test_a_name_windows_keeps_for_itself_is_no_id(files, topic_id):
    why = refusal(files, {topic_id: NEW})
    assert "a name Windows keeps for itself" in why and "Nothing of the file was used" in why
    assert tu.plan(files, {"console": NEW, "com10": others(1)["new_topic_0"]})[0]["why"] == []


@pytest.mark.parametrize("tag", ["#ReelsViral", "#reelsviral"])
def test_a_hashtag_the_bank_never_carries_is_refused_in_a_file_too(files, tag):
    from src.topic_policy import banned_hashtags, lint_bank
    assert banned_hashtags([tag, "#history"]) == [tag]
    rows = tu.plan(files, {"spirit_of_st_louis": {**NEW, "hashtags": ["#aviation", tag]},
                           "tower": {"hashtags": [tag]}, "bridge": {"hashtags": ["#history"]}})
    assert [bool(r["why"]) for r in rows] == [True, True, False]
    assert all(f"Hashtags: {tag} is never used here" in r["why"][0] for r in rows[:2])
    assert any("remove the #ReelsViral hashtag" in p for p in lint_bank({"topics": [
        {"id": "x", "title": "X", "hashtags": [tag]}]}))                     # the bank's own rule, by the same test


def test_the_list_is_read_once_for_a_whole_file(files, monkeypatch):
    from src import unesco
    from tests.test_rc104_add import write_list
    write_list(unesco.CACHE_FILE)
    read, parse, fromstring = [], unesco.ET.parse, unesco.ET.fromstring
    monkeypatch.setattr(unesco.ET, "parse", lambda *a, **k: read.append("parse") or parse(*a, **k))
    monkeypatch.setattr(unesco.ET, "fromstring", lambda *a, **k: read.append("fromstring") or fromstring(*a, **k))
    rows = tu.plan(files, {"tower": {"unesco_id": 956}, "bridge": {"unesco_id": 4242}, "lake": {"unesco_id": 364},
                           "town_on_the_sandbank": LISTED, "stone_birds": {**NEW, "unesco_id": 274}})
    assert read == ["parse"]                                        # rc104 as built: twice for every record
    assert [bool(r["why"]) for r in rows] == [False, True, False, False, False]


def test_the_words_say_topics_where_a_file_adds_them(files):
    from src.telegram_ui import BUTTON_LIMIT, SCREENS
    for code in ("v2.facts", "v2.factsok", "v2.factsundo"):
        assert SCREENS[code][1] == "Topic file" and "fact" not in control.AUDIT_NAMES[code].lower()
    token = send(files, others(2))
    text, rows = files.handle("v2.facts", token)
    assert "<b>New: 2 topics</b>" in text and "Changed" not in text           # rc104 as built: "Changed: 0 topics"
    assert "Changes for 1 topic" in files.handle("v2.facts", send(files, {"tower": {"sub_theme": "Towers"}}))[0]
    both = others(3) | {i: {"sub_theme": "Changed"} for i in ("tower", "bridge", "lake")}
    labels = [b["text"] for row in files.handle("v2.facts", send(files, both))[1] for b in row]
    assert "✅ Add 3, change 3" in labels and all(len(label) <= BUTTON_LIMIT for label in labels)
    for longest in ("✅ Add 40, change 100", "↩️ Try the rest again", "📄 Back to the file"):
        assert len(longest) <= BUTTON_LIMIT


@pytest.mark.parametrize("text", [
    '{"tower":{"hook":"one"},"tower ":{"hook":"two"}}',
    '{"tower":{"hook":"one"," hook":"two"}}',
    '{"tower":{"location":{"name":"one","name\\u200b":"two"}}}',
])
def test_normalization_cannot_silently_replace_a_second_record_or_field(text):
    with pytest.raises(Refusal, match="twice"):
        tu.parse(text.encode())


def test_refreshing_a_claimed_topic_applies_and_removes_location_theme_and_hashtags(cuba):
    former = topic(cuba)
    token = send(cuba, {"tower": FIX})
    cuba.handle("v2.factsok", token)
    now = tu.as_claimed(cuba, {**former, "run_label": "ours"})
    for field in ("location", "hashtags", "sub_theme"):
        assert now[field] == topic(cuba)[field]
    assert now["run_label"] == "ours"
    cuba.handle("v2.factsundo", token)
    restored = tu.as_claimed(cuba, now)
    for field in ("location", "hashtags", "sub_theme"):
        assert restored[field] == former[field]


def test_file_created_facts_still_need_evidence_after_an_edit_a_second_add_and_an_undo(files):
    from src import fact_sheet
    key = "spirit_of_st_louis"
    token = send(files, {key: FULL})
    files.handle("v2.factsok", token)
    assert fact_sheet.loaded_missing(topic(files, key), []) == [1, 2, 3, 4, 5, 6]
    edit = send(files, {key: {"hook": "How did a pilot see where the plane was going?"}})
    files.handle("v2.factsok", edit)
    files.handle("v2.factsok", send(files, others(1)))
    files.handle("v2.factsundo", edit)
    assert fact_sheet.loaded_missing(topic(files, key), []) == [1, 2, 3, 4, 5, 6]
    files.handle("v2.factsundo", token)
    assert topic(files, key) is None


@pytest.mark.parametrize("undo", [False, True])
def test_mixed_file_recovers_the_edits_and_the_added_topics_together(files, monkeypatch, undo):
    class PowerCut(BaseException):
        pass

    key = "spirit_of_st_louis"
    token = send(files, {key: FULL, "tower": RECORD})
    if undo:
        files.handle("v2.factsok", token)
    with monkeypatch.context() as failure, pytest.raises(PowerCut):
        failure.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsundo" if undo else "v2.factsok", token)
    # A fresh PipelineDatabase is how the bot reads the same files at restart.
    assert topic(files)["key_facts"] == (rc103.OLD["key_facts"] if undo else FACTS)
    assert (topic(files, key) is None) == undo
    assert (key in searches(files)) != undo
    assert not files.topic_bank_file.with_suffix(".transaction.json").exists()


def test_a_mixed_import_checks_approval_again_with_the_database_locked(files, monkeypatch, tmp_path):
    rc103._review(files, tmp_path)
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    seed = files._seed_topics_from_json

    def approve_and_seed(**kwargs):
        if files.get_approval("r1")["decision"] == "pending":
            assert files.update_approval_decision("r1", "approved")
        seed(**kwargs)

    with monkeypatch.context() as changed, pytest.raises(Refusal, match="Nothing was changed"):
        changed.setattr(files, "_seed_topics_from_json", approve_and_seed)
        files.handle("v2.factsok", token)
    assert topic(files)["key_facts"] == rc103.OLD["key_facts"]
    assert topic(files, key) is None and key not in searches(files)


def test_undo_does_not_remove_a_topic_promoted_during_the_confirmation(files, monkeypatch):
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    files.handle("v2.factsok", token)
    seed = files._seed_topics_from_json

    def promote_and_seed(**kwargs):
        with files._conn() as conn:
            conn.execute("UPDATE topics SET priority=5 WHERE id=?", (key,))
        seed(**kwargs)

    with monkeypatch.context() as changed, pytest.raises(Refusal, match="Nothing was changed"):
        changed.setattr(files, "_seed_topics_from_json", promote_and_seed)
        files.handle("v2.factsundo", token)
    assert topic(files, key)["priority"] == 5 and key in searches(files)
    assert topic(files)["key_facts"] == FACTS


@pytest.mark.parametrize(("name", "data"), [
    (tu.QUERIES_NAME, b'{"incomplete":'),
    (tu.QUERIES_NAME, b'[]'),
    (tu.QUERIES_NAME, b'{"mine": {"a": 1}, "mine": {"a": 2}}'),
    ("topic_bank.json", b'{"topics": [5]}'),
    ("topic_bank.json", b'{"topics": [{"id": "a"}, {"id": "a"}]}'),
])
def test_import_never_replaces_an_unreadable_original_with_a_partial_copy(files, name, data):
    token = send(files, {"spirit_of_st_louis": NEW})
    target = files.topic_bank_file.with_name(name)
    target.write_bytes(data)
    before = state(files)
    with pytest.raises(Refusal, match="Nothing was changed"):
        files.handle("v2.factsok", token)
    assert state(files) == before


def test_a_file_changed_while_waiting_for_the_writer_is_retained(files, monkeypatch):
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    seed = files._seed_topics_from_json
    bank = files.topic_bank_file
    latest = json.loads(bank.read_bytes())
    latest["topics"][-1]["title"] = "The lake, corrected outside this import"

    def edit_before_seeding(**kwargs):
        bank.write_text(json.dumps(latest), encoding="utf-8")
        seed(**kwargs)
    with monkeypatch.context() as changed, pytest.raises(Refusal, match="Nothing was changed"):
        changed.setattr(files, "_seed_topics_from_json", edit_before_seeding)
        files.handle("v2.factsok", token)
    assert json.loads(bank.read_bytes()) == latest
    assert topic(files, "spirit_of_st_louis") is None and topic(files)["key_facts"] == rc103.OLD["key_facts"]


def test_undo_survives_a_restart_after_the_sqlite_commit(files, monkeypatch):
    class PowerCut(BaseException):
        pass

    key = "spirit_of_st_louis"
    token = send(files, {key: FULL, "tower": RECORD})
    files.handle("v2.factsok", token)
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "finish_change", raises(PowerCut()))
        files.handle("v2.factsundo", token)
    assert files.get_topic_by_id(key) is None and topic_store.interrupted(files.topic_bank_file)
    assert topic(files, key) is None and topic(files)["key_facts"] == rc103.OLD["key_facts"]
    assert not topic_store.interrupted(files.topic_bank_file) and key not in searches(files)


def test_recovery_checks_every_destination_before_writing_any(files):
    bank = files.topic_bank_file
    other = bank.with_name("unrelated.json")
    other.write_bytes(b"{}")
    journal = bank.with_suffix(".transaction.json")
    journal.write_text(json.dumps([
        {"path": str(bank.with_name(tu.QUERIES_NAME)), "value": {"new": {}}},
        {"path": str(other), "value": {"overwritten": {}}},
    ]), encoding="utf-8")
    before = state(files)
    with pytest.raises(ValueError, match="destination"):
        topic_store.recover(bank)
    assert state(files) == before and other.read_bytes() == b"{}"


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("mixed", [False, True])
def test_a_stop_before_writing_the_journal_never_consumes_the_button(files, monkeypatch, mixed, undo):
    class PowerCut(BaseException):
        pass

    items = {"tower": RECORD}
    if mixed:
        items["spirit_of_st_louis"] = FULL
    token = send(files, items)
    if undo:
        files.handle("v2.factsok", token)
    action = "v2.factsundo" if undo else "v2.factsok"
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(files, "_seed_topics_from_json", raises(PowerCut()))
        files.handle(action, token)
    assert topic(files)["key_facts"] == (FACTS if undo else rc103.OLD["key_facts"])
    if not undo:
        with pytest.raises(Refusal, match="undone already"):
            files.handle("v2.factsundo", token)
    text, _ = files.handle(action, token)
    assert ("Put back: 1 topic" if undo else "Changed: 1 topic") in text
    assert topic(files)["key_facts"] == (rc103.OLD["key_facts"] if undo else FACTS)


@pytest.mark.parametrize("undo", [False, True])
def test_recovery_of_mixed_writes_finishes_the_same_button_once(files, monkeypatch, undo):
    class PowerCut(BaseException):
        pass

    token = send(files, {"tower": RECORD, "spirit_of_st_louis": FULL})
    if undo:
        files.handle("v2.factsok", token)
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsundo" if undo else "v2.factsok", token)
    assert topic(files)["key_facts"] == (rc103.OLD["key_facts"] if undo else FACTS)
    if undo:
        with pytest.raises(Refusal, match="undone already"):
            files.handle("v2.factsundo", token)
    else:
        assert "already: 2 topics" in files.handle("v2.factsok", token)[0]
        assert "Put back: 1 topic" in files.handle("v2.factsundo", token)[0]


def test_a_reserved_search_appearing_during_preview_stays_with_its_idea(files):
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW})
    path = files.topic_bank_file.with_name(tu.QUERIES_NAME)
    path.write_text(json.dumps({key: {"queries": ["A pending idea"]}}), encoding="utf-8")
    before = state(files)
    assert "picture search" in files.handle("v2.factsok", token)[0]
    assert state(files) == before and topic(files, key) is None
    files.asked.clear()
    another = send(files, {key: NEW})
    assert "picture search" in files.handle("v2.facts", another)[0]
    assert not files.asked


def test_a_subject_correction_after_import_stays_with_its_topic_on_undo(files):
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    files.handle("v2.factsok", token)
    path = files.topic_bank_file.with_name(tu.QUERIES_NAME)
    corrected = {key: {**searches(files)[key], "wikidata_title": "A correction under Pictures"}}
    path.write_text(json.dumps(corrected), encoding="utf-8")
    message, keys = files.handle("v2.factsundo", token)
    assert "picture search" in message and f"v2.factsundo:{token}" in codes(keys)
    assert topic(files, key) and searches(files) == corrected
    assert topic(files)["key_facts"] == rc103.OLD["key_facts"]


def test_two_overlapping_title_previews_cannot_commit_the_same_title(files):
    title = "The Rain Gauge of Korea"
    first = send(files, {"bridge": {"title": title}})
    second = send(files, {"tower": {"title": title}})
    files.handle("v2.factsok", first)
    assert "too close" in files.handle("v2.factsok", second)[0]
    assert topic(files, "bridge")["title"] == title and topic(files)["title"] == "The Unfinished Tower"


@pytest.mark.parametrize("new", [True, False])
def test_invalid_brackets_in_a_source_are_explained_in_the_chat(files, new):
    record = {"sources": [{"title": "Archive", "url": "https://["}]}
    if new:
        assert "public https" in refusal(files, {"flight": {**NEW, **record}})
    else:
        token = send(files, {"tower": record})
        assert "public https" in files.handle("v2.facts", token)[0]
    assert not files.asked and not topic_store.updates(files.topic_bank_file)


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("mixed", [False, True])
def test_restart_retains_a_review_protected_after_a_crash(files, monkeypatch, tmp_path, undo, mixed):
    class PowerCut(BaseException):
        pass

    rc103._review(files, tmp_path)
    records = {"tower": RECORD}
    key = "spirit_of_st_louis"
    if mixed:
        records[key] = NEW
    token = send(files, records)
    if undo:
        files.handle("v2.factsok", token)
        tu.kept_record(files, "r1", topic(files))
    before = state(files)
    store = topic_store.write_updates

    def after_replace(*args):
        store(*args)
        raise PowerCut

    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "write_updates", after_replace)
        files.handle("v2.factsundo" if undo else "v2.factsok", token)
    assert files.update_approval_decision("r1", "approved")
    assert topic(files)["key_facts"] == (FACTS if undo else rc103.OLD["key_facts"])
    assert state(files) == before
    assert files.get_approval("r1")["decision"] == "approved"
    assert bool(topic(files, key)) == (mixed and undo)


def test_restart_does_not_consume_the_journal_if_the_updates_cannot_be_read(files, monkeypatch):
    class PowerCut(BaseException):
        pass

    token = send(files, {"tower": RECORD, "spirit_of_st_louis": NEW})
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsok", token)
    updates = files.topic_bank_file.with_name(topic_store.UPDATES_FILE)
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path == updates:
            raise OSError("Cannot read back the new facts.")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as outage, pytest.raises(OSError):
        outage.setattr(Path, "read_text", read)
        topic(files)
    assert topic_store.interrupted(files.topic_bank_file)
    assert files.get_topic_by_id("tower")["key_facts"] == rc103.OLD["key_facts"]
    assert topic(files)["key_facts"] == FACTS
    assert not topic_store.interrupted(files.topic_bank_file)


def test_a_preview_with_new_facts_cannot_switch_to_a_different_source(files):
    files.handle("v2.factsok", send(files, {"tower": {"sources": RECORD["sources"]}}))
    token = send(files, {"tower": RECORD})
    other = [{"title": "Another archive", "url": "https://library.example.org/unrelated"}]
    files.handle("v2.factsok", send(files, {"tower": {"sources": other}}))
    assert "changed since" in files.handle("v2.factsok", token)[0]
    assert topic(files)["sources"] == other and topic(files)["key_facts"] == rc103.OLD["key_facts"]


def test_a_late_cancellation_is_never_reported_as_undone_when_it_could_not_be(files, monkeypatch):
    stop = threading.Event()
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    apply = tu._changed

    def after_commit(db, token):
        result = apply(db, token)
        stop.set()
        return result

    with monkeypatch.context() as wait, pytest.raises(Refusal, match="Undo"), operator_jobs.cancellable(stop):
        wait.setattr(tu, "_changed", after_commit)
        wait.setattr(tu, "_undone", raises(Refusal(tu.NOT_WRITTEN)))
        tu.job(files, token)
    assert topic(files, "spirit_of_st_louis") and topic(files)["key_facts"] == FACTS
    assert "Put back: 1 topic" in files.handle("v2.factsundo", token)[0]


def test_priority_won_after_undo_interruption_preserves_the_topic_and_search(files, monkeypatch):
    class PowerCut(BaseException):
        pass

    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    files.handle("v2.factsok", token)
    before = state(files)
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsundo", token)
    with files._conn() as conn:
        conn.execute("UPDATE topics SET priority = 4 WHERE id = ?", (key,))
    assert topic(files, key)["priority"] == 4 and state(files) == before
    assert topic(files, key)["priority"] == 4 and topic(files)["key_facts"] == FACTS


def test_a_damaged_journal_cannot_report_a_successful_add(files, monkeypatch):
    class PowerCut(BaseException):
        pass

    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsok", token)
    journal = files.topic_bank_file.with_suffix(".transaction.json")
    original = journal.read_bytes()
    assert b"Spirit of St. Louis" in original
    journal.write_bytes(original.replace(b"Spirit of St. Louis", b"A different topic", 1))
    with pytest.raises((ValueError, OSError)):
        topic(files)
    assert journal.exists() and files.get_topic_by_id(key) is None
    journal.write_bytes(original)
    assert topic(files, key)["title"] == NEW["title"]


@pytest.mark.parametrize("undo", [False, True])
def test_restart_can_finish_a_rollback_interrupted_after_a_sqlite_failure(files, monkeypatch, undo):
    class PowerCut(BaseException):
        pass

    from src import host_state
    token = send(files, {"spirit_of_st_louis": NEW, "tower": RECORD})
    if undo:
        files.handle("v2.factsok", token)
    before = state(files)
    with files._conn() as conn:
        conn.execute("""CREATE TRIGGER rejected BEFORE UPDATE OF key_facts_json ON topics
                        BEGIN SELECT RAISE(ABORT, 'rejected for test'); END""")
    original = host_state.write_bytes

    def cut_restore(path, data):
        if path == files.topic_bank_file and data == before[0][path.name]:
            raise PowerCut
        return original(path, data)

    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(host_state, "write_bytes", cut_restore)
        files.handle("v2.factsundo" if undo else "v2.factsok", token)
    with files._conn() as conn:
        conn.execute("DROP TRIGGER rejected")
    assert topic(files)["key_facts"] == (FACTS if undo else rc103.OLD["key_facts"])
    assert state(files) == before
    assert ("Put back: 1 topic" if undo else "New: 1 topic") in files.handle(
        "v2.factsundo" if undo else "v2.factsok", token)[0]


@pytest.mark.parametrize("broken", ["topic_bank.json", "image_queries.json"])
def test_a_search_for_another_idea_cannot_overwrite_an_unreadable_copy(files, monkeypatch, broken):
    from src import topic_proposer
    bank = files.topic_bank_file
    files.handle("v2.factsok", send(files, {"spirit_of_st_louis": NEW}))
    before = state(files)
    read = Path.read_text

    def unavailable(path, *args, **kwargs):
        if path == bank.with_name(broken):
            raise OSError("temporarily unreadable")
        return read(path, *args, **kwargs)

    with monkeypatch.context() as hold, pytest.raises(OSError):
        hold.setattr(topic_proposer, "BANK", bank)
        hold.setattr(topic_proposer, "QUERIES", bank.with_name(tu.QUERIES_NAME))
        hold.setattr(Path, "read_text", unavailable)
        topic_proposer.keep_spec("other_idea", {"queries": ["A separate proposal"]})
    assert state(files) == before


def test_an_edit_cannot_be_journaled_without_its_confirmation(files):
    bank = files.topic_bank_file
    before = state(files)
    with pytest.raises(ValueError, match="confirmation"):
        topic_store.commit(bank, bank.with_name(tu.QUERIES_NAME), None, None, entries={})
    assert state(files) == before
    assert not topic_store.interrupted(bank)


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize(("mixed", "write_number"), [(False, 1), (True, 1), (True, 3)])
def test_an_out_of_space_refusal_cannot_turn_into_a_commit_at_restart(files, monkeypatch, undo, mixed, write_number):
    import errno
    from src import host_state, telegram_state

    records = {"tower": RECORD}
    key = "spirit_of_st_louis"
    if mixed:
        records[key] = NEW
    token = send(files, records)
    if undo:
        files.handle("v2.factsok", token)
    snapshot = state(files)
    write = host_state.write_bytes
    count = 0

    def full(path, data):
        nonlocal count
        count += 1
        if count > write_number:   # the journal fits, all later writes from this point fail
            raise OSError(errno.ENOSPC, "full")
        return write(path, data)

    command = "v2.factsundo" if undo else "v2.factsok"
    with monkeypatch.context() as disk, pytest.raises(Refusal, match="Nothing was changed|change was refused"):
        disk.setattr(host_state, "write_bytes", full)
        files.handle(command, token)
    assert count > write_number
    assert topic(files)["key_facts"] == (FACTS if undo else rc103.OLD["key_facts"])
    assert state(files) == snapshot and not topic_store.interrupted(files.topic_bank_file)
    assert telegram_state.get(files, tu.UNDO if undo else tu.FILE, token)
    assert ("Put back" if undo else "Changed") in files.handle(command, token)[0]


def test_if_even_renaming_the_journal_fails_the_screen_must_say_the_result_is_unknown(files, monkeypatch):
    from src import host_state
    token = send(files, {"tower": RECORD})
    write = host_state.write_bytes
    journal = topic_store._journal(files.topic_bank_file)
    replace = Path.replace

    def full(path, data):
        if journal.is_file():
            raise OSError("no space")
        return write(path, data)

    def failed(path, target):
        if path == journal:
            raise OSError("rename unavailable")
        return replace(path, target)

    with monkeypatch.context() as disk, pytest.raises(Refusal, match="uncertain"):
        disk.setattr(host_state, "write_bytes", full)
        disk.setattr(Path, "replace", failed)
        files.handle("v2.factsok", token)
    assert topic_store.interrupted(files.topic_bank_file)


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("overlap", ["unrelated", "addition", "edit", "search"])
def test_recovery_distinguishes_an_unrelated_release_from_a_collision(files, monkeypatch, committed, overlap):
    from src import host_state, telegram_state

    class PowerCut(BaseException):
        pass

    bank = files.topic_bank_file
    own = bank.parent / "local"
    own.mkdir()
    queries = bank.with_name(tu.QUERIES_NAME)
    queries.write_text("{}", encoding="utf-8")

    previous = host_state.host_copy

    def local(path):
        p = Path(path)
        return own / p.name if p.parent == bank.parent and p.suffix == ".json" else previous(path)

    monkeypatch.setattr(host_state, "host_copy", local)
    assert local(bank).is_relative_to(own)
    assert local(Path("data/unrelated.json")) == previous(Path("data/unrelated.json"))
    key = "spirit_of_st_louis"
    token = send(files, {"tower": RECORD, key: NEW})
    with monkeypatch.context() as crash, pytest.raises(PowerCut):
        crash.setattr(topic_store, "finish_change" if committed else "write_updates", raises(PowerCut()))
        files.handle("v2.factsok", token)
    assert topic_store.interrupted(bank)
    shipped = json.loads(bank.read_bytes())
    shipped["topics"][1]["title"] = "A Changed Bridge"
    if overlap == "addition":
        shipped["topics"].append({"id": key, "title": "A Different Story", **rc103.OLD})
        shipped["total"] += 1
    elif overlap == "edit":
        shipped["topics"][0]["title"] = "Replaced In Release"
    elif overlap == "search":
        queries.write_text(json.dumps({key: {"queries": ["shipped words"]}}), encoding="utf-8")
    bank.write_text(json.dumps(shipped), encoding="utf-8")
    current_release = bank.read_bytes(), queries.read_bytes()
    for _ in range(2):
        topic(files)
        assert not topic_store.interrupted(bank)
        assert (bank.read_bytes(), queries.read_bytes()) == current_release
        by = {t["id"]: t for t in topic_store.read_bank(bank)["topics"]}
        assert by["bridge"]["title"] == "A Changed Bridge"
        finished = committed or overlap == "unrelated"
        assert bool(telegram_state.get(files, tu.UNDO, token)) == finished
        assert bool(telegram_state.get(files, tu.FILE, token)) != finished
        assert bool(by.get(key)) == (finished or overlap == "addition")
        if overlap == "addition":
            assert by[key]["title"] == "A Different Story"
        if overlap == "search":
            assert searches(files)[key] == {"queries": ["shipped words"]}
        if overlap == "unrelated":
            assert by["tower"]["key_facts"] == FACTS and searches(files)[key]["queries"]
        elif not committed:
            assert by["tower"]["key_facts"] == rc103.OLD["key_facts"]
        if local(bank).is_file():
            assert {t["id"] for t in json.loads(local(bank).read_bytes())["topics"]} <= {key}


def test_one_undo_restores_a_title_reused_in_the_same_file(files):
    old = topic(files)["title"]
    token = send(files, {"tower": {"title": "An Iron Spire"}, "second_tower": {**NEW, "title": old}})
    text, _ = files.handle("v2.factsok", token)
    assert "Changed: 1 topic" in text and "New: 1 topic" in text
    text, _ = files.handle("v2.factsundo", token)
    assert "Put back: 1 topic" in text and topic(files)["title"] == old
    assert topic(files, "second_tower") is None and "second_tower" not in searches(files)


@pytest.mark.parametrize("partial", [True, False])
def test_the_failed_cancellation_panel_offers_the_working_undo(files, monkeypatch, partial):
    import time
    from src import config
    from tests.test_rc86_a19_authorise_first import _rig

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, fake, dash, *_ = _rig(files, monkeypatch)
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": RECORD})
    apply = tu._changed

    def after_save(db, key):
        result = apply(db, key)
        next(iter(bot.jobs.active.values()))[1].set()
        return result

    with monkeypatch.context() as wait:
        wait.setattr(tu, "_changed", after_save)
        if partial:
            wait.setattr(tu, "_never_run", lambda *_: "temporarily busy")
        else:
            wait.setattr(tu, "_undone", raises(Refusal(tu.NOT_WRITTEN)))
        bot.start_operator_job(tu.JOB_TITLE, lambda: tu.job(files, token), resource=tu.RESOURCE,
                               navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
        bot.drain()
        for _ in range(100):
            if not bot.jobs.active:
                break
            time.sleep(0.05)
    panel = fake.messages[dash]
    assert "Undo" in panel["text"] and topic(files, key)
    actions = codes(json.loads(panel["reply_markup"])["inline_keyboard"])
    callback = next(code for code in actions if code.startswith("v2.factsundo:"))
    command, args = callback.split(":", 1)
    assert args == token
    assert "Out of the queue again: 1 topic" in files.handle(command, args)[0]
    assert not topic(files, key) and topic(files)["key_facts"] == rc103.OLD["key_facts"]


class _TopicPanel:
    """The bot's actual Jobs, result and restart handlers with a synchronous worker and no Telegram transport."""
    _panel_origin = {}

    def __init__(self, db):
        self.db, self.jobs = db, operator_jobs.Jobs(db)
        self.replies, self.notices = [], []

    def _current_panel(self, mid):
        return mid

    def _background(self):
        return self

    def submit(self, work):
        work()

    def update_navigation_target(self, target, text, buttons):
        self.replies.append((text, buttons))
        return True

    def notify(self, text, **kwargs):
        self.notices.append((text, kwargs))
        return 5

    def start(self, token):
        from src.telegram_bot import TelegramApprovalBot
        return TelegramApprovalBot.start_operator_job(self, tu.JOB_TITLE, lambda: tu.job(self.db, token),
                                                      resource=tu.RESOURCE, navigation=(9, False, 0), subject="file")


def test_a_cancel_at_the_last_checkpoint_cannot_hide_the_saved_result(files, monkeypatch):
    doc = send(files, {"tower": RECORD, "spirit_of_st_louis": NEW})
    screen, cancel = _TopicPanel(files), []
    run, check = tu.job, operator_jobs.checkpoint
    finished = []

    def returned(*args):
        result = run(*args)
        finished.append(True)
        return result

    def late_cancel():
        if finished and not cancel:
            cancel.append(screen.jobs.cancel(next(iter(screen.jobs.active))))
        check()

    monkeypatch.setattr(tu, "job", returned)
    monkeypatch.setattr(operator_jobs, "checkpoint", late_cancel)
    key = screen.start(doc)
    assert cancel and json.loads(files.get_setting("operator_job:" + key))["state"] == "completed"
    text, rows = screen.replies[-1]
    assert "saved" in text and f"v2.factsundo:{doc}" in codes(rows)
    assert "Put back: 1 topic" in files.handle("v2.factsundo", doc)[0]


def test_a_cancel_after_completion_cannot_reopen_the_job(files):
    screen = _TopicPanel(files)
    attempts = []
    finish = screen.update_navigation_target

    def during_delivery(target, text, buttons):
        if "v2.factsundo:" in " ".join(codes(buttons)):
            attempts.append(screen.jobs.cancel(next(iter(screen.jobs.active))))
        return finish(target, text, buttons)

    screen.update_navigation_target = during_delivery
    key = screen.start(send(files, {"spirit_of_st_louis": NEW}))
    assert attempts == [False] and json.loads(files.get_setting("operator_job:" + key))["state"] == "completed"


@pytest.mark.parametrize("release", [False, True], ids=["ordinary", "release"])
@pytest.mark.parametrize("at", ["write_updates", "finish_change", "deliver"])
def test_a_restart_offers_only_the_actual_saved_file_undo(files, monkeypatch, at, release, tmp_path):
    from src import config, telegram_bot
    from src.db import PipelineDatabase

    class PowerCut(BaseException):
        pass

    old = send(files, {"lake": {"region_group": "Asia"}})
    files.handle("v2.factsok", old)
    doc = send(files, {"tower": RECORD, "spirit_of_st_louis": NEW})
    screen = _TopicPanel(files)
    reply = screen.update_navigation_target

    def cut(target, text, buttons):
        if f"v2.factsundo:{doc}" in codes(buttons):
            raise PowerCut
        return reply(target, text, buttons)

    with monkeypatch.context() as power, pytest.raises(PowerCut):
        if at == "deliver":
            power.setattr(screen, "update_navigation_target", cut)
        else:
            power.setattr(topic_store, at, raises(PowerCut()))
        screen.start(doc)
    db = PipelineDatabase(db_path=files.db_path, topic_bank_file=files.topic_bank_file)
    assert db.get_topic_by_id("spirit_of_st_louis") and db.get_topic_by_id("tower")["key_facts"] == FACTS
    fresh = _TopicPanel(db)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(operator_jobs, "owner_state", lambda _: "gone")
    if release:
        import main
        from types import SimpleNamespace
        receipt = tmp_path / "receipt.json"
        receipt.write_text(json.dumps({"tag": "test-version", "outcome": "deployed", "at": "2026-12-30T00:00:00Z"}),
                           encoding="utf-8")
        monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
        notice = main.announce_release(db, SimpleNamespace(clear_chat=lambda: None), startup=True)
        assert "test-version" in notice and "Start them again" not in notice
    bot = telegram_bot.TelegramApprovalBot
    bot._say_cut_off_jobs(fresh)
    assert len(fresh.notices) == 1
    text, details = fresh.notices[0]
    expected = f"v2.factsundo:{doc}"
    assert "saved" in text.lower() and expected in codes([details["actions"]])
    bot._say_cut_off_jobs(fresh)
    assert len(fresh.notices) == 1
    panel, buttons = bot.jobs_view(fresh)
    assert "saved" in panel.lower() and expected in codes(buttons) and f"v2.factsundo:{old}" not in codes(buttons)
    assert "Put back: 1 topic" in files.handle("v2.factsundo", doc)[0]
    assert expected not in codes(bot.jobs_view(fresh)[1])
    assert not topic(files, "spirit_of_st_louis")
    assert len([r for r in db.list_audit_logs() if "spirit_of_st_louis" in r["payload"]]) == 2


@pytest.mark.parametrize("undo", [False, True])
def test_an_audit_failure_leaves_the_file_and_its_button_unchanged(files, monkeypatch, undo):
    import sqlite3
    token = send(files, {"tower": RECORD, "spirit_of_st_louis": NEW})
    if undo:
        files.handle("v2.factsok", token)
    snapshot = state(files)
    command = "v2.factsundo" if undo else "v2.factsok"
    with monkeypatch.context() as broken, pytest.raises(Refusal, match="Nothing was changed"):
        broken.setattr(files, "record_audit_event", raises(sqlite3.OperationalError("audit unavailable")))
        files.handle(command, token)
    assert state(files) == snapshot
    assert ("Put back" if undo else "Changed") in files.handle(command, token)[0]


@pytest.mark.parametrize("name", [NEW["title"], "The Iron Spire"])
def test_an_interrupted_change_cannot_duplicate_a_newly_shipped_title(files, monkeypatch, name):
    from src import host_state, telegram_state

    class PowerCut(BaseException):
        pass

    bank = files.topic_bank_file
    own = bank.parent / "own"
    own.mkdir()
    previous = host_state.host_copy

    def local(path):
        p = Path(path)
        return own / p.name if p.parent == bank.parent and p.suffix == ".json" else previous(path)

    monkeypatch.setattr(host_state, "host_copy", local)
    key = "spirit_of_st_louis"
    token = send(files, {key: NEW, "tower": {"title": "The Iron Spire"}})
    with monkeypatch.context() as power, pytest.raises(PowerCut):
        power.setattr(topic_store, "write_updates", raises(PowerCut()))
        files.handle("v2.factsok", token)
    released = json.loads(bank.read_bytes())
    released["topics"][1]["title"] = name
    bank.write_text(json.dumps(released), encoding="utf-8")
    assert not topic(files, key) and topic(files)["title"] == "The Unfinished Tower"
    assert telegram_state.get(files, tu.FILE, token) and not telegram_state.get(files, tu.UNDO, token)
    assert key not in searches(files) and topic(files, "bridge")["title"] == name


@pytest.mark.parametrize("mix", [False, True])
def test_same_minute_undos_identify_the_file_and_its_topics_even_after_restart(files, monkeypatch, mix):
    from src import config, telegram_bot
    from src.db import PipelineDatabase

    screen = _TopicPanel(files)
    jobs = []
    for i, (key, name) in enumerate([("spirit_of_st_louis", NEW["title"]), ("iron_lighthouse", "Iron Lighthouse")]):
        rows = {"tower": {"hook": f"Why did they build tower number {i + 1}?"}} if mix else {}
        token = send(files, {**rows, key: {**NEW, "title": name}})
        identifier = screen.start(token)
        job = json.loads(files.get_setting("operator_job:" + identifier))
        job.pop("delivery", None)
        job.update({"updated_at": "2026-12-30T18:29:00+00:00", "told": False})
        files.set_setting("operator_job:" + identifier, json.dumps(job))
        jobs.append((key, name, token, identifier))

    db = PipelineDatabase(db_path=files.db_path, topic_bank_file=files.topic_bank_file)
    restarted = _TopicPanel(db)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(operator_jobs, "owner_state", lambda _: "gone")
    bot = telegram_bot.TelegramApprovalBot
    bot._say_cut_off_jobs(restarted)
    assert len(restarted.notices) == 1
    alert, details = restarted.notices[0]
    panel, buttons = bot.jobs_view(restarted)
    for text, actions in [(alert, details["actions"]), (panel, [b for row in buttons for b in row])]:
        labels = {b["callback_data"]: b["text"] for b in actions if "v2.factsundo:" in b["callback_data"]}
        assert len(labels) == len(set(labels.values())) == 2
        for _key, name, token, _identifier in jobs:
            label = labels["v2.factsundo:" + token]
            assert len(label) <= 28
            number = label.split("#", 1)[1]
            assert number.isdecimal()
            line = next(line for line in text.splitlines() if f"#{number} " in line)
            assert name in line and ("Unfinished Tower" in line) == mix
    older = jobs[0][2]
    text, _ = files.handle("v2.factsundo", older)
    assert not db.get_topic_by_id("spirit_of_st_louis") and db.get_topic_by_id("iron_lighthouse")
    panel, buttons = bot.jobs_view(restarted)
    assert NEW["title"] not in panel and "Iron Lighthouse" in panel
    assert f"v2.factsundo:{jobs[1][2]}" in codes(buttons)
    if mix:
        # Only the addition was undone. The tower belongs to a later edit until that edit is undone.
        assert "changed since" in text and f"v2.factsundo:{older}" in codes(buttons)
        assert db.get_topic_by_id("tower")["hook"] == "Why did they build tower number 2?"
        files.handle("v2.factsundo", jobs[1][2])
        assert db.get_topic_by_id("tower")["hook"] == "Why did they build tower number 1?"
        assert not db.get_topic_by_id("iron_lighthouse")
        assert "Put back: 1 topic" in files.handle("v2.factsundo", older)[0]
        assert db.get_topic_by_id("tower")["hook"] == "h"
    assert f"v2.factsundo:{older}" not in codes(bot.jobs_view(restarted)[1])


def _saved_without_delivery(db, key, name):
    token = send(db, {key: {**NEW, "title": name}})
    identifier = _TopicPanel(db).start(token)
    job = json.loads(db.get_setting("operator_job:" + identifier))
    job.pop("delivery", None)
    db.set_setting("operator_job:" + identifier, json.dumps({**job, "told": False}))
    return token, identifier


@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize("saved", [False, True])
def test_earlier_chat_reports_an_interruption_before_or_after_saving(files, monkeypatch, tmp_path, saved, release):
    import time
    from datetime import UTC, datetime

    from src import config, telegram_bot

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(operator_jobs, "owner_state", lambda _: "gone")
    if saved:
        token, identifier = _saved_without_delivery(files, "spirit_of_st_louis", NEW["title"])
    else:
        identifier = "beforeapply"
        job = {"id": identifier, "title": tu.JOB_TITLE, "resource": tu.RESOURCE, "state": "running",
               "updated_at": datetime.now(UTC).isoformat()}
        files.set_setting("operator_job:" + identifier, json.dumps(job))
    screen = _TopicPanel(files)
    bot = telegram_bot.TelegramApprovalBot(files, bot_token="1:test", chat_id="1", approver_ids={"1"})
    bot._last_maintenance = time.monotonic()
    monkeypatch.setattr(bot, "_api", lambda method, **kw: [] if method == "getUpdates" else pytest.fail(method))
    monkeypatch.setattr(bot, "notify", screen.notify)
    if release:
        import main
        from types import SimpleNamespace
        receipt = tmp_path / "receipt.json"
        receipt.write_text(json.dumps({"tag": "test-version", "outcome": "deployed", "at": "2026-12-30T00:00:00Z"}),
                           encoding="utf-8")
        monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
        notice = main.announce_release(files, SimpleNamespace(clear_chat=lambda: None), startup=True)
        assert "test-version" in notice and tu.JOB_TITLE not in notice
    bot.poll_once()
    bot.poll_once()
    assert len(screen.notices) == 1
    text, details = screen.notices[0]
    assert tu.JOB_TITLE in text and "jobs:" in codes(details["buttons"])
    assert json.loads(files.get_setting("operator_job:" + identifier))["told"] is True
    if saved:
        assert NEW["title"] in text and "saved" in text.lower()
        assert f"v2.factsundo:{token}" in codes(details["buttons"])
    else:
        assert "saved" not in text.lower() and "factsundo" not in str(details)


@pytest.mark.parametrize("damaged", [None, [], {"added": None}, {"added": "?"}, {"now": [1]}, {},
                                     {"now": {}, "before": 4}])
def test_one_damaged_saved_file_never_hides_another_job(files, monkeypatch, damaged):
    from src import config, telegram_bot, telegram_state

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(operator_jobs, "owner_state", lambda _: "gone")
    bad, _ = _saved_without_delivery(files, "spirit_of_st_louis", NEW["title"])
    good, _ = _saved_without_delivery(files, "iron_lighthouse", "Iron Lighthouse")
    telegram_state.put(files, tu.UNDO, bad, {"tower": damaged})
    fresh = _TopicPanel(files)
    bot = telegram_bot.TelegramApprovalBot
    bot._say_cut_off_jobs(fresh)
    assert len(fresh.notices) == 1
    notice, details = fresh.notices[0]
    panel, buttons = bot.jobs_view(fresh)
    for text, rows in [(notice, [details["actions"]]), (panel, buttons)]:
        assert "Iron Lighthouse" in text
        assert f"v2.factsundo:{good}" in codes(rows) and f"v2.factsundo:{bad}" not in codes(rows)
    with pytest.raises(Refusal, match="read"):
        tu._undone(files, bad)
    assert telegram_state.get_record(files, tu.UNDO, bad) == {"tower": damaged}
    assert "Out of the queue again" in files.handle("v2.factsundo", good)[0]
    assert topic(files, "spirit_of_st_louis") and not topic(files, "iron_lighthouse")


def test_legacy_saves_keep_their_labels_when_jobs_changes_order(files, monkeypatch):
    from src import config, telegram_bot, telegram_state

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(operator_jobs, "owner_state", lambda _: "gone")
    for key, name in [("spirit_of_st_louis", NEW["title"]), ("iron_lighthouse", "Iron Lighthouse")]:
        token, identifier = _saved_without_delivery(files, key, name)
        telegram_state.put(files, "topic-file-result", identifier, {"token": token})
    screen = _TopicPanel(files)
    bot = telegram_bot.TelegramApprovalBot
    bot._say_cut_off_jobs(screen)
    actions = screen.notices[0][1]["actions"]
    _, buttons = bot.jobs_view(screen)

    def labels(rows):
        return {b["callback_data"]: b["text"] for row in rows for b in row if "v2.factsundo:" in b["callback_data"]}

    assert len(set(labels(buttons).values())) == 2
    assert labels([actions]) == labels(buttons)
