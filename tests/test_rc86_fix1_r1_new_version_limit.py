"""rc86 bot fixes 1, fix round 1, R1: "Make a new version" at the limit refuses before anything is changed.

`prepare_new_version` read no count: at the limit it cancelled the bookings, recorded the decision and sent the run
back, `new_version` launched the worker, and the worker refused (review experiment E1: bookings [('reel',
'blocked')] -> [], run status `regenerate`, 1 worker, "...is being made again..."). Now it refuses first: 0 bookings
cancelled, the run's status unchanged, 0 decision_reason rows, 0 workers launched, and the reply states the limit."""
from datetime import timedelta

import pytest

import main as main_module
from src import control, notifications
from src.release import ReleaseBlocked
from tests.test_qf110_posting_survives_updates import two_bookings as two_bookings

OPEN = ("pending", "waiting", "blocked")


@pytest.fixture
def blocked(two_bookings, monkeypatch, tmp_path):
    """The reviewer's scene: run_bad's Reel was held at its slot (a blocked booking), run_good's posted."""
    c, slot = two_bookings

    def publish_run(rid, **k):
        if rid == "run_bad":
            raise ReleaseBlocked("Release blocked: facts: x")
        return {"status": "published", "publish_result": {}}
    c.publish_run = publish_run
    c.post_due(now=slot + timedelta(minutes=1))
    monkeypatch.setattr(main_module, "OUTPUT_DIR", tmp_path)
    return c


def _bookings(c, run_id="run_bad"):
    return [(p["kind"], p["status"]) for p in c.db.list_scheduled_posts(OPEN, run_id=run_id)]


def _make_a_new_version(c, run_id="run_bad"):
    launched = []

    def launch(extra):
        launched.append(list(extra))
        return notifications.Outcome("started", done=True)
    reply = main_module.new_version(c, run_id, lambda rid: main_module.rerender_reply(c, rid, launch))
    return getattr(reply, "text", reply), launched


def test_at_the_limit_nothing_is_cancelled_recorded_or_launched_and_the_reply_says_why(blocked):
    c = blocked
    c.db.set_setting(control.REGENERATIONS_PREFIX + "run_bad", str(control.MAX_REGENERATIONS))
    before = _bookings(c)
    assert before == [("reel", "blocked")]
    reply, launched = _make_a_new_version(c)
    assert _bookings(c) == before                                          # 0 bookings cancelled
    assert c.db.get_run("run_bad")["status"] == "scheduled"                # the run's status unchanged
    assert c.db.get_setting("decision_reason:run_bad") is None             # 0 decision_reason rows
    assert launched == []                                                  # 0 workers launched
    assert reply == ("♻️ This video has had 2 new versions, the most allowed, so no new version is made. Nothing was "
                     "changed: its booking stays as it was, and Book again or Cancel booking still work.")
    assert "is being made again" not in reply


def test_the_refusal_is_the_method_s_own_so_every_caller_gets_it(blocked):
    c = blocked
    c.db.set_setting(control.REGENERATIONS_PREFIX + "run_bad", str(control.MAX_REGENERATIONS))
    refusal = c.prepare_new_version("run_bad")
    assert refusal and "the most allowed, so no new version is made" in refusal
    assert _bookings(c) == [("reel", "blocked")] and c.db.get_run("run_bad")["status"] == "scheduled"


def test_one_version_under_the_limit_it_is_made_as_before(blocked):
    c = blocked
    c.db.set_setting(control.REGENERATIONS_PREFIX + "run_bad", str(control.MAX_REGENERATIONS - 1))
    reply, launched = _make_a_new_version(c)
    assert _bookings(c) == [] and c.db.get_run("run_bad")["status"] == "regenerate"
    assert launched == [["--regenerate-from", "run_bad", "--topic-id", "01_topic"]]
    assert "is being made again" in reply


def test_a_reel_that_may_be_live_is_still_said_first_at_the_limit(blocked):
    """The limit never hides the more urgent refusal: check the platforms."""
    c = blocked
    c.db.set_setting(control.REGENERATIONS_PREFIX + "run_bad", str(control.MAX_REGENERATIONS))
    c.db.record_publication("01_topic", "run_bad", "coordinator", "unknown", {})
    assert "may already be live" in c.prepare_new_version("run_bad")
    assert _bookings(c) == [("reel", "blocked")]
