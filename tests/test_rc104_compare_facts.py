"""A script comparison can use the saved facts shown at confirmation, never research replacements."""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import claude_compare as compare
from src import fact_sheet
from src.operator_jobs import Refusal
from src.script_engine import ScriptEngine
from tests import test_rc102_compare as previous
from tests.test_rc102_compare import world as world


REAL_LOAD = fact_sheet.load
VERIFY_CLAIMS = ScriptEngine.verify_claims


@pytest.fixture
def sheets(world, monkeypatch):
    saved = {**copy.deepcopy(previous.SHEET), fact_sheet.STAMP: "edition-one"}
    state = {"current": saved}
    monkeypatch.setattr(previous, "SHEET", saved)
    topics = [{"id": key, "title": f"The {key.upper()}", fact_sheet.STAMP: "edition-one"} for key in "abcde"]
    monkeypatch.setattr(previous, "TOPICS", topics)
    monkeypatch.setattr(fact_sheet, "load", lambda *a, **k: copy.deepcopy(state["current"]))
    monkeypatch.setattr(fact_sheet, "on_subject", lambda s, t: None if fact_sheet.outdated(s, t) else s)
    monkeypatch.setattr(fact_sheet, "build", lambda *a, **k: pytest.fail("a comparison cannot research a sheet"))
    monkeypatch.setattr(fact_sheet, "ensure", lambda *a, **k: pytest.fail("a comparison cannot ensure a sheet"))
    return state


def ask(world, mode=""):
    buttons = compare.screen(world.db, "pictures a b c d e" if mode else "a")[1]
    return buttons[0][0]["callback_data"].partition(":")[2]


def change(sheets, mode):
    sheet = copy.deepcopy(sheets["current"])
    if mode == "removed":
        sheet = None
    elif mode == "stale":
        sheet[fact_sheet.STAMP] = "different-edition"
    elif mode == "too-thin":
        sheet["facts"] = sheet["facts"][:1]
    elif mode == "replaced":
        sheet["facts"][0]["statement"] = "This is a different measurement."
    elif mode == "corrupt":
        sheet["facts"] = "unreadable"
    sheets["current"] = sheet


BAD = ["removed", "stale", "too-thin", "replaced", "corrupt"]


@pytest.mark.parametrize("kind", BAD)
def test_consent_has_expired_if_the_sheet_is_no_longer_the_same(world, sheets, kind):
    token = ask(world)
    change(sheets, kind)
    with pytest.raises(Refusal, match="fact sheet|saved facts"):
        compare.confirmed(world.db, token)
    assert not world.seen and not world.judged


@pytest.mark.parametrize("kind", BAD)
@pytest.mark.parametrize("mode", ["", "pictures"])
def test_a_sheet_changed_while_queued_stops_before_preparing_photos_or_writing(world, sheets, monkeypatch, mode, kind):
    topics, limit, chosen = compare.confirmed(world.db, ask(world, mode))
    change(sheets, kind)
    monkeypatch.setattr(compare, "pictures_of", lambda *a, **k: pytest.fail("no photo checks before valid facts"))
    with pytest.raises(Refusal, match="fact sheet|saved facts"):
        compare.job(world.coordinator, topics, limit, chosen)
    assert not world.seen and not world.judged


@pytest.mark.parametrize("arm", ["with", "without", "gemini"])
@pytest.mark.parametrize("kind", BAD)
def test_a_writers_own_entry_point_cannot_rebuild(world, sheets, tmp_path, monkeypatch, arm, kind):
    topics, limit, _ = compare.confirmed(world.db, ask(world))
    change(sheets, kind)

    def forbidden(*a, **k):
        pytest.fail("writer called for an unapproved sheet")
    monkeypatch.setattr(world.coordinator, "_write_and_check_script", forbidden)
    with pytest.raises(Refusal, match="fact sheet|saved facts"):
        compare.write_one(world.coordinator, topics[0], arm, tmp_path, compare.Purse(world.db, "test", limit))
    assert not world.seen and not world.judged


def test_a_different_sheet_between_writers_never_goes_to_the_second_writer(world, sheets):
    topics, limit, mode = compare.confirmed(world.db, ask(world))
    world.on_write = lambda: change(sheets, "replaced")
    with pytest.raises(Refusal, match="fact sheet|saved facts"):
        compare.job(world.coordinator, topics, limit, mode)
    assert len(world.seen) == 1 and not world.judged


def test_a_replacement_after_the_last_writer_is_not_used_to_judge(world, sheets):
    topics, limit, mode = compare.confirmed(world.db, ask(world))

    def last_writer():
        if len(world.seen) == len(compare.ARMS) - 1:
            change(sheets, "replaced")
    world.on_write = last_writer
    with pytest.raises(Refusal, match="fact sheet|saved facts"):
        compare.job(world.coordinator, topics, limit, mode)
    assert len(world.seen) == len(compare.ARMS) and not world.judged


def test_the_same_sheet_is_accepted_across_the_entire_comparison(world, sheets):
    topics, limit, mode = compare.confirmed(world.db, ask(world))
    compare.job(world.coordinator, topics, limit, mode)
    assert len(world.seen) == len(compare.ARMS) and world.judged


def test_no_library_seed_for_a_missing_sheet(tmp_path, monkeypatch):
    from src import host_state, script_library

    path = tmp_path / "absent.json"
    monkeypatch.setattr(fact_sheet, "_path", lambda *a, **k: path)
    monkeypatch.setattr(host_state, "host_copy", lambda p: path)
    monkeypatch.setattr(script_library, "seed_fact_sheet", lambda *a: pytest.fail("read-only comparison"))
    with pytest.raises(Refusal, match="fact sheet"):
        compare._comparison_sheet({"id": "missing"})
    assert not path.exists()


@pytest.mark.parametrize("wrong", ["topic", "statement", "reuse"])
def test_no_usable_saved_facts_at_the_start(world, sheets, monkeypatch, wrong):
    if wrong == "topic":
        sheets["current"]["topic_id"] = "another-topic"
    elif wrong == "statement":
        sheets["current"]["facts"][0]["statement"] = ["bad"]
    else:
        monkeypatch.setattr("src.script_library.reuses", lambda step: step != "facts")
    with pytest.raises(Refusal, match="fact sheet"):
        ask(world)
    assert not world.seen and not world.judged


@pytest.mark.parametrize("field", ["disputed", "hedge", "sources", "id", "evidence", "quote", "tier", "duplicated"])
def test_the_sheet_must_supply_the_writer_and_the_checkers_before_any_photo_call(world, sheets, field):
    saved = sheets["current"]
    if field == "sources":
        saved.pop("sources")
    elif field == "tier":
        saved["sources"][0].pop("tier")
    elif field == "duplicated":
        saved["facts"][1]["id"] = saved["facts"][0]["id"]
    elif field == "quote":
        saved["facts"][0]["evidence"][0].pop("quote")
    else:
        saved["facts"][0].pop(field)
    with pytest.raises(Refusal, match="fact sheet"):
        ask(world, "pictures")
    assert not world.seen


@pytest.mark.parametrize("arm", ["with", "without", "gemini"])
@pytest.mark.parametrize("change_at_verify", ["missing", "new", "wrong-topic", "expired", "unchanged"])
def test_the_real_claim_checker_cannot_seed_or_switch_the_writers_facts(
        tmp_path, monkeypatch, world, arm, change_at_verify):
    from src import host_state, script_engine, script_library

    path = tmp_path / "facts.json"
    baseline = {**copy.deepcopy(previous.SHEET), "rules_version": fact_sheet.RULES_VERSION,
                "topic_id": "a", "built_at": datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(baseline), encoding="utf-8")
    calls, seeded = [], []
    monkeypatch.setattr(fact_sheet, "load", REAL_LOAD)
    monkeypatch.setattr(fact_sheet, "_path", lambda *a, **k: path)
    monkeypatch.setattr(host_state, "host_copy", lambda p: path)
    monkeypatch.setattr(fact_sheet, "strongly_sourced", lambda *a: True)
    monkeypatch.setattr(script_library, "seed_fact_sheet", lambda *a: seeded.append(True) or False)
    monkeypatch.setattr(script_engine.ScriptPackage, "model_validate", lambda p: p)
    monkeypatch.setattr(script_engine, "recall_kept_length", lambda payload: None)
    monkeypatch.setattr(script_engine, "normalize_saved", lambda payload: payload)
    # Stop following the real sheet lookup and before any call to a model.
    monkeypatch.setattr(script_engine, "validate_structure", lambda pkg: calls.append(True) or ["probe complete"])
    topics, limit, _ = compare.confirmed(world.db, ask(world))

    def write(self, topic, run_id, run_dir, dry):
        assert self.script_engine._sheets["a"] == baseline
        saved = copy.deepcopy(baseline)
        if change_at_verify == "missing":
            path.unlink()
        else:
            if change_at_verify == "wrong-topic":
                saved["topic_id"] = "b"
            elif change_at_verify == "new":
                saved["facts"][0]["statement"] = "The gate has six arches."
            elif change_at_verify == "expired":
                saved["built_at"] = (datetime.now(UTC) - timedelta(days=75)).isoformat()
            path.write_text(json.dumps(saved), encoding="utf-8")
        VERIFY_CLAIMS(self.script_engine, {"topic_id": "a", "fact_sheet": True}, topic)

    monkeypatch.setattr(type(world.coordinator), "_write_and_check_script", write)
    args = (world.coordinator, topics[0], arm, tmp_path, compare.Purse(world.db, "test", limit))
    if change_at_verify == "unchanged":
        assert not compare.write_one(*args)["failed"] and calls == [True]
    else:
        with pytest.raises(Refusal, match="fact sheet|saved facts"):
            compare.write_one(*args)
        assert not calls
    assert not seeded
    # No special mode may leak out to normal work on this thread, even on failure.
    if change_at_verify == "missing":
        assert fact_sheet.load("a") is None and seeded == [True]


def test_a_comparison_never_reads_another_topic_or_writes_back(monkeypatch):
    from contextvars import Context

    calls = []

    def disk(*args):
        calls.append(args)
        return previous.SHEET

    def accept(sheet):
        if sheet is None:
            raise Refusal("wrong topic or depth")
        return sheet

    monkeypatch.setattr(fact_sheet, "_read_sheet", disk)
    with fact_sheet.read_only("a", accept):
        assert fact_sheet.load("a", max_age_days=3650) is previous.SHEET
        assert calls == [("a", fact_sheet.FACT_SHEET_MAX_AGE_DAYS, False, False)]
        with pytest.raises(Refusal):
            fact_sheet.load("b")
        with pytest.raises(Refusal):
            fact_sheet.load("a", deep=True)
        assert len(calls) == 1
        for action in (fact_sheet.save, fact_sheet.ensure, fact_sheet.build):
            with pytest.raises(RuntimeError, match="only read"):
                action({})
        # An unrelated job retains the established policy even with a comparison running.
        Context().run(fact_sheet.load, "b", max_age_days=3650)
        assert calls[-1] == ("b", 3650, False, True)
    fact_sheet.load("a", deep=True)
    assert calls[-1] == ("a", fact_sheet.FACT_SHEET_MAX_AGE_DAYS, True, True)


@pytest.mark.parametrize("value", ["2", -1, True, {"of": 1}, {"of": 2, "missing": "ab"},
                                   {"of": True, "missing": []}, {"of": 0, "missing": ["one"]}])
def test_malformed_optional_metadata_stops_before_the_writers_prompt(world, sheets, value):
    saved = sheets["current"]
    if isinstance(value, dict):
        saved["loaded"] = value
    else:
        saved["facts"][0]["key_fact"] = 1
        saved["facts"][1]["key_fact"] = value
    with pytest.raises(Refusal, match="fact sheet"):
        ask(world, "pictures")
    assert not world.seen


def test_valid_loaded_counts_and_key_fact_numbers_reach_confirmation(world, sheets):
    saved = sheets["current"]
    saved["loaded"] = {"of": 3, "missing": ["one"]}
    saved["facts"][0]["key_fact"] = 1
    saved["facts"][1]["key_fact"] = 2
    assert fact_sheet.loaded_line(saved).startswith("2 of")
    assert fact_sheet.best_facts_note(saved)
    assert ask(world, "pictures")
