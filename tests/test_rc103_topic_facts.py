"""rc103: checked records for topics that still wait in the queue, sent to the bot as a file (src/topic_updates.py)."""
import itertools
import json
import re
import time
from datetime import UTC, datetime

import pytest

from src import control, fact_sheet, topic_intake, topic_store, topic_updates as tu
from src.db import PipelineDatabase
from src.operator_jobs import Refusal
from tests import test_rc93_look as look93

bench = look93.bench
FACTS = [f"The tower is about {n}0 metres from wall {n}." for n in range(1, 7)]
RECORD = {
    "hook": "Why did builders leave a tower unfinished for 400 years?",
    "key_facts": FACTS,
    "sources": [{"title": "City museum: the unfinished tower", "url": "https://museum.example.org/tower"}],
    "traps": ["Never say that the tower fell."],
}
OLD = {"hook": "h", "key_facts": ["Old and wrong."], "sources": [{"title": "Old page", "url": "https://old.example.org/"}],
       "sensitivity": [], "region_group": "Europe"}


@pytest.fixture
def desk(tmp_path):
    bank = tmp_path / "topic_bank.json"
    names = {"tower": "The Unfinished Tower", "bridge": "A Rope Bridge", "lake": "The Salt Lake"}
    bank.write_text(json.dumps({"topics": [{"id": i, "title": t, **OLD} for i, t in names.items()], "total": 3}),
                    encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)
    db.handle = control.make_command_handler(db, lambda: None, lambda *a: "")
    return db


def send(db, records):
    return tu.receive(db, json.dumps(records).encode())


def topic(db, topic_id="tower"):
    return PipelineDatabase(db_path=db.db_path, topic_bank_file=db.topic_bank_file).get_topic_by_id(topic_id)


def codes(rows):
    return [b["callback_data"] for row in rows for b in row]


def why(db, record, topic_id="tower"):
    return "; ".join(tu.plan(db, tu.parse(json.dumps({topic_id: record}).encode()))[0]["why"])


# ------------------------------------------------------------------ the way through the chat
def test_a_file_is_shown_then_changes_the_topic_and_holds_after_a_restart(desk):
    token = send(desk, {"tower": RECORD})
    text, rows = desk.handle("v2.facts", token)
    assert "New facts for 1 topic" in text and "Nothing has changed yet" in text
    assert f"v2.factsok:{token}" in codes(rows)
    page, _ = desk.handle("v2.facts", f"{token}:1")
    assert "➖ Old and wrong." in page and f"➕ {FACTS[0]}" in page and "museum.example.org" in page
    assert "➖ h" in page and f"➕ {RECORD['hook']}" in page and "➕ Never say that the tower fell." in page
    assert topic(desk)["key_facts"] == ["Old and wrong."]      # looking changes nothing
    text, rows = desk.handle("v2.factsok", token)
    assert "Changed: 1 topic" in text and f"v2.factsundo:{token}" in codes(rows)
    now = topic(desk)                                          # opened again: the bank is synced at every start
    assert {f: now[f] for f in RECORD} == RECORD and now["status"] == "queued"
    assert topic(desk, "lake")["key_facts"] == ["Old and wrong."]


def test_the_same_file_twice_changes_nothing_more(desk):
    desk.handle("v2.factsok", token := send(desk, {"tower": RECORD}))
    held = topic_store.updates(desk.topic_bank_file)
    with pytest.raises(Refusal, match="used already"):
        desk.handle("v2.factsok", token)
    text, rows = desk.handle("v2.facts", send(desk, {"tower": RECORD}))
    assert "nothing new" in text and not [c for c in codes(rows) if c.startswith("v2.factsok")]
    assert topic_store.updates(desk.topic_bank_file) == held


def test_undo_puts_back_what_stood_there_once(desk):
    desk.handle("v2.factsok", send(desk, {"tower": {"region_group": "West Asia"}}))
    before = topic(desk)
    token = send(desk, {"tower": RECORD})
    desk.handle("v2.factsok", token)
    assert "Put back: 1 topic" in desk.handle("v2.factsundo", token)[0]
    assert topic(desk) == before and before["region_group"] == "West Asia" and "traps" not in before
    with pytest.raises(Refusal, match="undone already"):
        desk.handle("v2.factsundo", token)


def test_undo_leaves_a_topic_that_was_changed_again_or_is_being_made(desk):
    first = send(desk, {"tower": RECORD, "lake": RECORD})
    desk.handle("v2.factsok", first)
    assert "Changed: 1 topic" in desk.handle("v2.factsok", send(desk, {"tower": {"traps": ["A later note."]}}))[0]
    desk.create_run("r1", "lake")
    text = desk.handle("v2.factsundo", first)[0]
    assert "Put back: 0 topics" in text and "changed since" in text and "being made" in text
    assert topic(desk)["traps"] == ["A later note."] and topic(desk, "lake")["key_facts"] == FACTS


# ------------------------------------------------------------------ which topics
@pytest.mark.parametrize("status", ["producing", "pending_approval", "approved", "scheduled", "timeout", "publishing",
                                    "publish_unknown", "published"])
def test_a_topic_with_a_video_under_way_or_out_is_never_changed(desk, status):
    token = send(desk, {"tower": RECORD})
    desk.create_run("r1", "tower")                             # after the file was shown
    desk.update_run("r1", status)
    text, _ = desk.handle("v2.factsok", token)
    assert "Nothing was changed" in text and topic(desk)["key_facts"] == ["Old and wrong."]
    assert why(desk, RECORD)


@pytest.mark.parametrize("status", ["in_production", "published", "archived", "rejected", "failed"])
def test_a_topic_out_of_the_queue_is_never_changed(desk, status):
    desk.record_topic_status("tower", status)
    assert why(desk, RECORD) and not why(desk, RECORD, "lake")


def test_a_topic_that_was_posted_and_queued_again_is_never_changed(desk):
    desk.record_topic_status("tower", "published")
    desk.record_topic_status("tower", "queued")
    assert why(desk, RECORD) == "it was posted already"


def test_a_booked_post_of_the_topic_refuses_it(desk):
    desk.create_run("r1", "tower")
    desk.update_run("r1", "failed")
    assert not why(desk, RECORD)
    desk.add_scheduled_post("r1", "carousel", "2027-01-05T14:00:00+00:00", [])
    assert why(desk, RECORD) == "a post of it is booked"


def test_a_run_reads_the_record_again_once_it_has_the_topic(desk):
    chosen = {**desk.get_topic_by_id("tower"), "hook_form": "kept"}
    desk.handle("v2.factsok", send(desk, {"tower": RECORD}))
    now = tu.as_claimed(desk, chosen)
    assert now["key_facts"] == FACTS and now["traps"] == RECORD["traps"] and now["hook_form"] == "kept"
    import inspect

    import main
    claimed = inspect.getsource(main.PipelineCoordinator.run_cycle)
    taken = claimed.index('"in_production", run_id=run_id)')
    assert taken < claimed.index("topic = as_claimed(self.topic_engine, topic)")


# ------------------------------------------------------------------ the rules
@pytest.mark.parametrize(("change", "said"), [
    ({"answer": "x"}, "unknown field: answer"),
    ({"status": "queued"}, "unknown field: status"),
    ({"sources": None}, "Sources: each needs"),
    ({"sources": []}, "1 to 10 sources"),
    ({"sources": [{"title": "Page", "url": "http://museum.example.org/"}]}, "not a public https page"),
    ({"sources": [*RECORD["sources"], {"title": "Page", "url": "https://127.0.0.1/"}]}, "not a public https page"),
    ({"sources": [{"title": "museum.example.org", "url": "https://www.museum.example.org/x"}]}, "only a web address"),
    ({"key_facts": FACTS[:5]}, "it has 5 facts and needs 6"),
    ({"key_facts": [*FACTS, FACTS[0]]}, "a fact stands twice"),
    ({"key_facts": [*FACTS, ""]}, "Facts: it must be a list"),
    ({"key_facts": "one"}, "Facts: it must be a list"),
    ({"key_facts": [*FACTS, "In 1650 the town was slaughtered."]}, "speak of deaths"),
    ({"hook": "The tower."}, "first sentence"),
    ({"title": "The Salt Lake"}, "too close to another topic's"),
])
def test_a_record_that_breaks_a_rule_is_refused_and_says_why(desk, change, said):
    record = {k: v for k, v in {**RECORD, **change}.items()}
    assert said in why(desk, record)
    text, _ = desk.handle("v2.facts", token := send(desk, {"tower": record, "lake": RECORD}))
    assert "1 topic refused" in text
    desk.handle("v2.factsok", token)                           # the others are changed all the same
    assert topic(desk)["key_facts"] == ["Old and wrong."] and topic(desk, "lake")["key_facts"] == FACTS


def test_new_facts_need_their_sources_beside_them(desk):
    assert "need their sources" in why(desk, {"key_facts": FACTS})


def test_a_reason_for_care_is_added_but_never_taken_away(desk):
    desk.handle("v2.factsok", send(desk, {"tower": {"sensitivity": ["deaths"]}}))
    assert topic(desk)["sensitivity"] == ["deaths"]
    assert "may not be taken away: deaths" in why(desk, {"sensitivity": []})
    assert not why(desk, {"sensitivity": ["deaths", "war"]})


def test_deciding_an_open_question_of_care_is_said(desk):
    from src.topic_policy import UNASSESSED
    bank = json.loads(desk.topic_bank_file.read_text(encoding="utf-8"))
    bank["topics"][0]["sensitivity"] = [UNASSESSED]
    desk.topic_bank_file.write_text(json.dumps(bank), encoding="utf-8")
    desk._seed_topics_from_json()
    page = desk.handle("v2.facts", send(desk, {"tower": {"sensitivity": []}}) + ":1")[0]
    assert "no longer counts as sensitive" in page


@pytest.mark.parametrize("data", [b"\xff\xfe", b"[]", b"{}", b"{", b'{"a": 1}',
                                  b'{"a": {"hook": "x"}, "a": {"hook": "y"}}', b" " * (tu.MAX_BYTES + 1)])
def test_a_file_that_is_no_list_of_records_is_refused(desk, data):
    with pytest.raises(Refusal):
        tu.receive(desk, data)


def test_an_unknown_topic_is_named(desk):
    assert why(desk, RECORD, "nowhere") == "no topic has this ID"


# ------------------------------------------------------------------ the store
def test_a_release_that_changes_the_same_field_wins(desk):
    desk.handle("v2.factsok", send(desk, {"tower": RECORD}))
    bank = json.loads(desk.topic_bank_file.read_text(encoding="utf-8"))
    bank["topics"][0]["hook"] = "What did the release say about 12 towers?"
    desk.topic_bank_file.write_text(json.dumps(bank), encoding="utf-8")
    now = topic(desk)
    assert now["hook"] == "What did the release say about 12 towers?" and now["key_facts"] == FACTS


def test_adding_a_topic_never_writes_the_changes_into_the_bank(desk, tmp_path):
    desk.handle("v2.factsok", token := send(desk, {"tower": RECORD}))
    bank = desk.topic_bank_file
    value = topic_store.read_bank(bank)
    value["topics"].append({"id": "new", "title": "A New One"})
    topic_store.commit(bank, tmp_path / "image_queries.json", {**value, "total": 4}, {})
    raw = {t["id"]: t for t in json.loads(bank.read_text(encoding="utf-8"))["topics"]}
    assert raw["tower"] == {"id": "tower", "title": "The Unfinished Tower", **OLD} and "new" in raw
    assert topic(desk)["key_facts"] == FACTS
    desk.handle("v2.factsundo", token)
    assert topic(desk)["key_facts"] == ["Old and wrong."]


def test_an_unreadable_store_is_never_written_over(desk):
    store = desk.topic_bank_file.with_name(topic_store.UPDATES_FILE)
    store.write_text("{", encoding="utf-8")
    text, _ = desk.handle("v2.factsok", send(desk, {"tower": RECORD}))
    assert "Nothing was changed" in text and "cannot be read" in text and store.read_text(encoding="utf-8") == "{"
    assert topic(desk)["key_facts"] == ["Old and wrong."]


# ------------------------------------------------------------------ what the record is used for
def _sheet(db, **more):
    facts = [{"id": f"F{i}", "statement": f"The unfinished tower has {i} rooms.", "kind": "other", "disputed": False,
              "hedge": "", "evidence": [{"url": "https://museum.example.org/tower", "tier": 1, "fetch": "",
                                         "quote": f"The unfinished tower has {i} rooms."}]} for i in range(1, 9)]
    fact_sheet.save({"topic_id": "tower", "built_at": datetime.now(UTC).isoformat(), "facts": facts, "sources": [
        {"title": "City museum: the unfinished tower", "url": "https://museum.example.org/tower", "tier": 1}], **more})


def test_a_changed_record_leads_to_a_new_fact_sheet_and_undo_to_the_old_one(desk, monkeypatch):
    built = []
    monkeypatch.setattr(fact_sheet, "build", lambda t, **k: built.append(t["key_facts"]) or {"facts": []})
    monkeypatch.setattr(fact_sheet, "research_hold", lambda: None)
    monkeypatch.setattr(fact_sheet, "_rechecked_cards", lambda *a: None)
    _sheet(desk)
    old = desk.get_topic_by_id("tower")
    fact_sheet.ensure(old)
    assert not built and not fact_sheet.needs_research(old) and topic_intake.sheet_on_file(old)
    fact_sheet.note_rebuild_refused("tower", "too few")
    token = send(desk, {"tower": RECORD})
    assert "researched again" in desk.handle("v2.factsok", token)[0]
    new = desk.get_topic_by_id("tower")
    assert fact_sheet.needs_research(new) and topic_intake.sheet_on_file(new) is None
    assert not fact_sheet.rebuild_refused_recently("tower")
    fact_sheet.ensure(new)
    assert built == [FACTS]
    desk.handle("v2.factsundo", token)
    fact_sheet.ensure(desk.get_topic_by_id("tower"))
    assert built == [FACTS]                                    # nothing was built since: the old sheet stands again
    _sheet(desk, **{topic_store.STAMP: new[topic_store.STAMP]})
    assert fact_sheet.needs_research(desk.get_topic_by_id("tower")) and not fact_sheet.needs_research(new)


def test_a_new_region_alone_researches_nothing(desk):
    _sheet(desk)
    assert "researched again" not in desk.handle("v2.factsok", send(desk, {"tower": {"region_group": "Oceania"}}))[0]
    assert not fact_sheet.needs_research(desk.get_topic_by_id("tower"))


def test_the_writer_is_told_the_traps_and_only_then(monkeypatch):
    from src import script_engine
    asked = []

    def stop(system, prompt, *a, **k):
        asked.append(prompt)
        raise RuntimeError("asked")
    monkeypatch.setattr(script_engine, "_structured", stop)
    monkeypatch.setattr(script_engine.fact_sheet, "as_prompt", lambda sheet: "")
    engine = script_engine.ScriptEngine()
    monkeypatch.setattr(engine, "_sheet", lambda topic: {"facts": [], "sources": []})
    plain = {"id": "tower", "title": "The Unfinished Tower", "location": {}, "key_facts": [], "hook": ""}
    for one in (plain, {**plain, "traps": RECORD["traps"]}):
        with pytest.raises(RuntimeError, match="asked"):
            engine._generate_with_claude(one, "")
    assert "TRAPS" not in asked[0] and "- Never say that the tower fell." in asked[1]


# ------------------------------------------------------------------ the file in the chat
@pytest.fixture
def chat(bench, db, monkeypatch):
    bench.db.topic_bank_file = db.topic_bank_file
    numbers, user = itertools.count(9000), int(next(iter(bench.bot.approver_ids)))
    bench.bot.command_handler = control.make_command_handler(bench.db, lambda: None, lambda *a: "")
    bench.files = []
    monkeypatch.setattr(bench.bot, "download_image", lambda item: bench.files.append(item) or bytearray(bench.data))

    def send_(data, name="topics.json", size=100, **message):
        bench.data, n = data, next(numbers)
        update = {"update_id": n, "message": {
            "message_id": n, "from": {"id": user}, "chat": {"id": int(bench.bot.chat_id)}, "date": int(time.time()),
            "document": {"file_id": "f", "file_name": name, "file_size": size}, **message}}
        bench.bot._process_update(update, bench.bot.command_handler)
        bench.bot.drain()
    bench.send = send_
    return bench


def test_a_file_sent_to_the_bot_opens_its_page_in_the_navigator(chat):
    waiting = next(t for t in chat.db.list_all_topics() if t["status"] == "queued" and not t.get("sensitivity"))
    chat.send(json.dumps({waiting["id"]: RECORD}).encode())
    assert "New facts for 1 topic" in chat.text() and "Nothing has changed yet" in chat.text()
    assert re.search(r"v2\.factsok:\S+", str(chat.chat.messages[chat.home()]))
    assert chat.db.get_topic_by_id(waiting["id"])["key_facts"] == waiting["key_facts"]


def test_a_file_that_cannot_be_used_says_so_and_changes_nothing(chat):
    chat.send(b"not json")
    assert "The file was not used" in chat.text() and "not readable JSON" in chat.text()
    chat.send(b"{}", size=tu.MAX_BYTES + 1)
    assert "larger than" in chat.text() and len(chat.files) == 1        # a large one is never fetched


def test_another_file_or_a_command_with_a_file_is_not_taken_for_one(chat):
    assert not chat.bot._facts_file({"document": {"file_name": "photo.jpg"}})
    assert not chat.bot._facts_file({"document": {"file_name": "a.json"}, "caption": "/issue this is wrong"})
    assert chat.bot._facts_file({"document": {"file_name": "A.JSON"}, "caption": "January"})


def test_every_page_fits_one_message(desk):
    long = {**RECORD, "key_facts": [f"{n} " + "word " * 58 for n in range(1, 16)],
            "traps": [f"{n} " + "never " * 48 for n in range(1, 16)]}
    records = {f"unknown_{n}_{'x' * 60}": RECORD for n in range(90)}
    token = send(desk, {"tower": long, **records})
    shown = [desk.handle("v2.facts", f"{token}:{n}")[0] for n in range(12)]
    assert max(map(len, shown)) < 4096 and sum(s.count("➕ 15 ") for s in dict.fromkeys(shown)) == 2
    assert all(len(c.encode()) <= 64 for c in codes(desk.handle("v2.facts", token)[1]) + [f"v2.factsundo:{token}"])
    assert len(desk.handle("v2.factsok", token)[0]) < 4096
