"""A script comparison can use the saved facts shown at confirmation, never research replacements."""

import copy

import pytest

from src import claude_compare as compare
from src import fact_sheet
from src.operator_jobs import Refusal
from tests import test_rc102_compare as previous
from tests.test_rc102_compare import world as world


@pytest.fixture
def sheets(world, monkeypatch):
    saved = {fact_sheet.STAMP: "edition-one",
             "facts": [dict(previous.SHEET["facts"][0], id=f"F{i}") for i in range(fact_sheet.MIN_VERIFIED_FACTS)]}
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
