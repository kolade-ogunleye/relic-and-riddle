"""rc86 bot fixes 1, fix round 2, F2: the limit refusal for a run held before booking names what works.

"Make a new version" is offered on a run that is not booked and is held only because it was approved before the
review proof existed. At the regeneration limit it was refused with "... so no new version is made. Nothing was
changed.": why, but nothing to do instead (the blocked-booking form names Book again and Cancel booking, which that
run does not have). It now ends with the fresh start that works for its topic as it stands, the one sentence
main._fresh_start_words gives every other limit refusal; the blocked-booking sentence is unchanged."""
import pytest

import main as main_module
from src import control

SAID = "This video has had 2 new versions, the most allowed, so no new version is made. "
BLOCKED = SAID + "Nothing was changed: its booking stays as it was, and Book again or Cancel booking still work."


@pytest.fixture
def held(db, tmp_path, monkeypatch):
    """A finished dry run with no booking, held before posting, at the limit: "Make a new version" is its remedy
    (posting_view.legacy_new_version, said true here: its proof records are not this test's subject)."""
    c = main_module.PipelineCoordinator.__new__(main_module.PipelineCoordinator)
    c.db = db
    db.create_run("held", "01_topic")
    (tmp_path / "held").mkdir()
    (tmp_path / "held" / "m.mp4").write_bytes(b"0")
    db.update_run("held", "simulated", master_video_path=tmp_path / "held" / "m.mp4")
    db.set_setting(control.REGENERATIONS_PREFIX + "held", str(control.MAX_REGENERATIONS))
    monkeypatch.setattr("src.posting_view.legacy_new_version", lambda db, run_id: True)
    return c


def test_a_run_held_before_booking_is_told_its_topic_s_fresh_start(held):
    c = held
    reply = c.prepare_new_version("held")
    fresh = main_module._fresh_start_words(c.db, "held")
    assert fresh == "Render the topic again from the queue for a fresh start."
    assert reply == SAID + "Nothing was changed. " + fresh        # the tip: it ended at "Nothing was changed."
    assert c.db.get_run("held")["status"] == "simulated" and c.db.get_setting("decision_reason:held") is None
    c.db.record_topic_status("01_topic", "rejected", "held")      # its topic set aside: the other fresh start
    aside = c.prepare_new_version("held")
    assert aside == SAID + ("Nothing was changed. Its topic is set aside: restore it from the queue's “Can be "
                            "restored” list for a fresh start.")
    assert aside.endswith(main_module._fresh_start_words(c.db, "held"))
    # the two other forms, byte for byte: a blocked booking, and Make again on a rejected run
    assert main_module.regeneration_limit_refusal(c.db, "held", booked=True) == BLOCKED
    assert main_module.regeneration_limit_refusal(c.db, "held") == SAID + main_module._fresh_start_words(c.db, "held")
