"""A caption the operator corrected stays corrected in a new version that keeps the script, and is said to be gone in
one that writes it again (rc93; production, 25 December 2026: "same pictures, no blurring")."""
import json

import pytest
import test_b1209_short_take_2026_12_09 as takes
import test_rc90_edit_text as edits

from src import operator_copy, telegram_bot
from src.credits import asset_attribution
from src.llm import ProviderUnavailable
from src.trace_check import FactCheckRefused

run = edits.run
TOPIC = {"id": "01_topic", "title": "Topic 1"}
CREDIT = asset_attribution({"artist": "A. Smith", "title": "Wall.jpg", "license": "CC BY 4.0",
                            "source_url": "https://commons.wikimedia.org/wiki/File:Wall.jpg",
                            "license_url": "https://creativecommons.org/licenses/by/4.0/"})
WRONG, RIGHT = "A wall of wood.\n\n#History", "A wall of stone.\n\n#History"


@pytest.fixture
def world(db, monkeypatch, tmp_path, curated_payload):
    """r_old was reviewed, its caption corrected there; make(reason) produces the new version of it."""
    script = dict(takes._ninety(curated_payload).model_dump(), origin="claude", guardrail_passed=True, caption=WRONG)
    coord, seen = takes._coordinator(db, monkeypatch, tmp_path, dict(script, caption="Written again."), [44.0], script)
    monkeypatch.setattr(coord, "_script_from_previous",
                        lambda fb: dict(script) if fb.get("reason") == "other" else None)
    coord.checked = []
    monkeypatch.setattr(coord, "_verify_final_copy", lambda p, topic, approved=None: coord.checked.append(approved))
    operator_copy.edited(db, "r_old", {"caption": RIGHT + "\n\n" + CREDIT})

    def make(reason, run_id="r_new", source="r_old"):
        coord._operator_feedback = {"reason": reason, "from_run": source, "previous": script}
        if db.get_run(run_id) is None:
            db.create_run(run_id, "01_topic")
            (tmp_path / run_id).mkdir()
        coord._produce_and_publish(TOPIC, run_id, tmp_path / run_id, True, True, "queued")
        saved = json.loads((tmp_path / run_id / "verified_script.json").read_text(encoding="utf-8"))
        return seen["rendered"], saved
    coord.make, coord.seen, coord.script = make, seen, script
    return coord


def test_a_kept_script_keeps_the_corrected_caption(world):
    shown, saved = world.make("other")
    assert shown["caption"] == saved["caption"] == RIGHT             # credits are written for this version's pictures
    assert "operator_copy_note" not in shown
    assert world.checked[0]["caption"] == WRONG                      # only what the correction changed is judged again
    shown, _ = world.make("other", "r_third", source="r_new")        # and in the version after it
    assert shown["caption"] == RIGHT


def test_words_the_operator_took_out_stay_out(world):
    world.script["caption"] = "The wall is 900 years old.\n" + WRONG
    operator_copy.edited(world.db, "r_old", {"caption": WRONG})      # the false first sentence removed, nothing else
    shown, _ = world.make("other")
    assert shown["caption"] == WRONG and "operator_copy_note" not in shown


def test_a_script_written_again_says_the_caption_was_not_kept(world):
    shown, _ = world.make("hook")
    assert shown["caption"] == "Written again."
    note = "✏️ Your corrected caption was not kept: the text was written again. Please check it."
    assert shown["operator_copy_note"] == note and "operator_copy_note" in telegram_bot.V2_NOTE_KEYS
    world._operator_feedback = None                                  # resumed after a restart: still said
    world._produce_and_publish(TOPIC, "r_new", world.db.db_path.parent / "r_new", True, True, "queued")
    assert world.seen["rendered"]["operator_copy_note"] == note
    shown, _ = world.make("other", "r_third", source="r_new")        # it is not put into the text that replaced it
    assert shown["caption"] == WRONG and "operator_copy_note" not in shown


def test_a_correction_the_check_refuses_beside_the_script_is_left_out_and_said(world, monkeypatch):
    def refuse(payload, topic, approved=None):
        if approved is not None:
            raise FactCheckRefused("not supported", ())
    monkeypatch.setattr(world, "_verify_final_copy", refuse)
    shown, _ = world.make("other")
    assert shown["caption"] == WRONG and "the fact check refused it" in shown["operator_copy_note"]


def test_with_no_checker_the_correction_is_not_lost(world, monkeypatch):
    def down(payload, topic, approved=None):
        raise ProviderUnavailable("no tier answers")
    monkeypatch.setattr(world, "_verify_final_copy", down)
    with pytest.raises(ProviderUnavailable):
        world.make("other")
    saved = json.loads((world.db.db_path.parent / "r_new" / "verified_script.json").read_text(encoding="utf-8"))
    assert saved["caption"] == RIGHT                                 # the resumed run starts from it


def test_edit_text_records_what_was_accepted_and_nothing_that_was_refused(run, monkeypatch):
    db = run.db
    run.edit_copy("review", {"caption": "A wall of 12 metres.", "title": "The harbour wall"})
    assert json.loads(db.get_setting(operator_copy.KEY + "review"))["kept"] == {
        "caption": "A wall of 12 metres.\n\n#History"}               # the unchanged title is no correction
    monkeypatch.setattr(run, "_verify_final_copy", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    db.update_run("review", "pending_approval")
    run.edit_copy("review", {"first_comment": "Built in a day?"})
    assert "first_comment" not in json.loads(db.get_setting(operator_copy.KEY + "review"))["kept"]
