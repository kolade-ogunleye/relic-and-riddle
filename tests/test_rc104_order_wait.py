"""The worker can take a minute to collect a replacement request from a review."""

from datetime import datetime, timedelta, timezone

import pytest

from src import control


@pytest.fixture
def progress(db):
    db.create_run("original", "01_topic")
    db.update_run("original", "pending_approval")
    db.record_approval("original", "01_topic", message_id=27)
    assert db.update_approval_decision("original", "regenerate", "operator")

    def unexpected_order(*args, **kwargs):
        pytest.fail("Opening Progress must never place an order")

    return control.make_command_handler(db, lambda: None, unexpected_order)


def _age(db, seconds):
    at = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision_timestamp=? WHERE run_id='original'", (at,))


@pytest.mark.parametrize("command", ["cprog", "progress"])
def test_waiting_for_the_first_update(db, progress, command):
    _age(db, 40)
    before = db.get_approval("original")
    text, buttons = progress(command, "")
    assert "New version requested" in text and "Topic 1" in text
    assert "Nothing is being made" not in text and "Step 1" not in text
    assert buttons[0][0]["callback_data"] == "cprog:"
    assert db.get_approval("original") == before and not db.get_active_progress()
    db.update_run("original", "regenerate")
    assert "New version requested" in progress(command, "")[0]


def test_recovered_review_can_order_again_after_an_earlier_failure(db, progress):
    db.create_run("failed_version", "01_topic")
    db.update_run("failed_version", "failed")
    before = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at=? WHERE run_id='failed_version'", (before,))
    assert "New version requested" in progress("cprog", "")[0]
    db.create_run("replacement", "01_topic")
    db.update_run("replacement", "failed")
    assert "New version requested" not in progress("cprog", "")[0]


@pytest.mark.parametrize("decision", ["pending", "approved", "rejected", "timeout"])
def test_no_longer_ordered(db, progress, decision):
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision=? WHERE run_id='original'", (decision,))
    assert "Nothing is being made" in progress("progress", "")[0]


def test_abandoned_order_and_live_worker_marker(db, progress):
    _age(db, control.REGEN_TAP_GRACE_SECONDS + 10)
    assert "Nothing is being made" in progress("progress", "")[0]
    db.update_run("original", "regenerate")
    key = control.REGEN_STARTING_PREFIX + "original"
    db.set_setting(key, str(control.clock.time()))
    assert "New version requested" in progress("progress", "")[0]
    db.set_setting(key, str(control.clock.time() - control.REGEN_STARTING_SECONDS - 10))
    assert "Nothing is being made" in progress("progress", "")[0]


def test_other_active_work_and_a_specific_old_card_keep_their_own_status(db, progress):
    db.create_run("elsewhere", "02_topic")
    db.update_run("elsewhere", "failed")
    assert "no longer current" in progress("cprog", db.run_key("elsewhere"))[0]
    db.create_run("running", "03_topic")
    db.set_active_progress("running", "Other topic", 2, 5, "Recording", 42)
    assert "Making Other topic" in progress("cprog", "")


@pytest.mark.parametrize("command", ["progress", "cprog"])
def test_linked_run_exists_before_its_first_update(db, progress, command):
    from src.version_review import VERSION

    _age(db, 40)
    db.update_run("original", "regenerate")
    key = control.REGEN_STARTING_PREFIX + "original"
    db.set_setting(key, str(control.clock.time() - 22))
    db.create_run("replacement", "01_topic", settings={VERSION + "replacement": "original"})
    assert db.get_run("replacement")["status"] == "producing"
    assert "New version requested" in progress(command, "")[0]
    db.set_active_progress("replacement", "Replacement", 1, 5, "Script", 43)
    assert "Making Replacement" in progress(command, "")
    db.update_run("replacement", "failed")
    db.clear_active_progress()
    assert "Nothing is being made" in progress(command, "")[0]


def test_unlinked_or_stale_run_cannot_keep_a_request_alive(db, progress):
    from src.version_review import VERSION

    _age(db, 40)
    db.update_run("original", "regenerate")
    db.create_run("unrelated", "01_topic")
    assert "New version requested" not in progress("progress", "")[0]
    db.set_setting(VERSION + "unrelated", "original")
    _age(db, control.REGEN_TAP_GRACE_SECONDS + 10)
    assert "New version requested" not in progress("progress", "")[0]
