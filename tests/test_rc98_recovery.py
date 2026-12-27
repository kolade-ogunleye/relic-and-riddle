"""What becomes of a topic whose run failed (rc98, src/recovery.py): each cause has its rule, no topic comes back that
is posted, booked or yours, and every surface says what the bot does."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import autopilot, recovery
from src.control import topic_disposition

NOW = datetime(2027, 1, 4, 15, 0, tzinfo=UTC)
COVERAGE = ("MissingAssetsError: Reel photo coverage: a photo shown again: beat 4 repeats beat 3; a photograph on "
            "screen over 6 s: beats 3-4 10.2 s. Add distinct photos or revise the storyboard")
SHORT = "MissingAssetsError: Only 8 of the 19 approved photos of '01_topic' are strong enough for the video (need 9)"
SCRIPT = ("RuntimeError: Script rejected by guardrail: REJECTED by fact checker: 1 untraceable claim(s): 'graphic: 23 "
          "is not in the fact sheet' (number check)")


@pytest.fixture
def world(db, monkeypatch):
    db.set_setting(autopilot.LIVE, "1")
    state = {"label": "v98", "set": "one", "ready": True}
    monkeypatch.setattr("src.release_info.release_label", lambda *a: state["label"])
    monkeypatch.setattr(recovery, "_set_of", lambda tid: state["set"])
    monkeypatch.setattr(recovery, "_ready", lambda tid: state["ready"])
    recovery.release_seen(db, NOW - timedelta(days=60))
    return state


def fail(db, error, tid="01_topic", status="failed", topic="failed", at=NOW, run=None):
    run = run or f"run_{tid}_{int(at.timestamp())}"
    if not db.get_run(run):
        db.create_run(run, tid)
    db.update_run(run, status, error=error)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (at.isoformat(), run))
    db.record_topic_status(tid, topic, run_id=run)
    return run


def status(db, tid="01_topic"):
    return db.get_topic_by_id(tid)["status"]


@pytest.mark.parametrize("error, topic, cause, ready", [   # the failed runs in production's log, 17 to 26 December
    (COVERAGE, "amber", recovery.PICTURES, True), (COVERAGE, "hal saflieni", recovery.PICTURES, True),
    (SCRIPT, "sanxingdui", recovery.SCRIPT, True), (SHORT, "aswan", recovery.PICTURES, False),
    ("RuntimeError: Script rejected by guardrail: Caption plus image credits exceeds Instagram's 2,200 characters.",
     "memnon", recovery.SCRIPT, True)])
def test_production_s_failures_each_get_their_way_back(db, world, error, topic, cause, ready):
    world["ready"] = ready
    run = fail(db, error)
    row = recovery.note(db, run, NOW)
    assert row["cause"] == cause
    assert (row["state"], status(db)) == {
        (recovery.PICTURES, True): (recovery.PARKED, "failed"), (recovery.PICTURES, False): (recovery.BACK, "queued"),
        (recovery.SCRIPT, True): (recovery.AGAIN, "failed")}[(cause, ready)]
    assert recovery.words(db, "01_topic")


def test_a_failure_from_before_this_version_comes_back_at_once(db, world):
    # Sanxingdui and the Amber Room: failed by a bug, and put back by hand after the release that fixed it
    fail(db, SCRIPT, "01_topic")
    fail(db, COVERAGE, "02_topic", at=NOW - timedelta(days=3))
    world["label"] = "v99"
    later = NOW + timedelta(hours=2)
    recovery.sweep(db, later)
    assert recovery.due_again(db, later) == ["02_topic"]   # one a day, the oldest first
    assert recovery.due_again(db, later) == []
    recovery.sweep(db, later + timedelta(days=1))
    assert recovery.due_again(db, later + timedelta(days=1)) == ["01_topic"]


def test_the_same_failure_again_waits_for_two_releases_and_then_it_is_yours(db, world):
    recovery.note(db, fail(db, SCRIPT), NOW)
    assert recovery.due_again(db, NOW) == [] and status(db) == "failed"
    at = NOW + timedelta(days=1)
    assert recovery.due_again(db, at) == ["01_topic"] and status(db) == "queued"
    row = recovery.note(db, fail(db, SCRIPT.replace("23", "41"), at=at), at)
    assert row["state"] == recovery.PARKED and "next version" in recovery.words(db, "01_topic")
    for n, label in enumerate(("v99", "v100"), 1):
        assert recovery.due_again(db, at + timedelta(days=n)) == []
        world["label"] = label
        assert recovery.due_again(db, at + timedelta(days=n)) == ["01_topic"]
        row = recovery.note(db, fail(db, SCRIPT, at=at + timedelta(days=n, hours=1)), at + timedelta(days=n, hours=1))
    assert row["state"] == recovery.OVER and recovery.words(db, "01_topic") == ""
    world["label"] = "v101"
    assert recovery.due_again(db, at + timedelta(days=30)) == []


def test_a_rollback_is_no_new_version(db, world):
    recovery.note(db, fail(db, COVERAGE), NOW)
    world["label"] = "v99"
    assert recovery.due_again(db, NOW + timedelta(days=1))
    recovery.note(db, fail(db, COVERAGE, at=NOW + timedelta(days=1)), NOW + timedelta(days=1))
    world["label"] = "v98"
    assert recovery.due_again(db, NOW + timedelta(days=2)) == []


def test_pictures_come_back_when_the_set_has_changed(db, world):
    recovery.note(db, fail(db, COVERAGE), NOW)
    assert recovery.due_again(db, NOW + timedelta(days=5)) == []
    world["set"] = "two"
    assert recovery.due_again(db, NOW + timedelta(days=5)) == ["01_topic"]


def test_facts_are_looked_up_again_after_a_week_twice(db, world):
    at, states = NOW, []
    for _ in range(3):
        states.append(recovery.note(db, fail(db, "FactStarvedTopicError: too few verified facts", topic="fact_starved",
                                             at=at), at)["state"])
        assert recovery.due_again(db, at + timedelta(days=6)) == []
        at += timedelta(days=7)
        recovery.due_again(db, at)
    assert states == [recovery.AGAIN, recovery.AGAIN, recovery.OVER]


@pytest.mark.parametrize("error", [
    "ConnectionError: HTTPSConnectionPool(host='x', port=443): Max retries exceeded", "ReadTimeout: Read timed out.",
    "HTTPError: 503 Server Error: Service Unavailable for url: https://x", "gaierror: [Errno 11001] getaddrinfo failed",
    "RuntimeError: upload failed: HTTP 502 Bad Gateway", "RuntimeError: status 503",
    "RuntimeError: ElevenLabs credits are used up"])
def test_a_line_that_is_down_is_a_service_out(db, world, error):
    assert recovery.cause_of(db, {"run_id": "r", "status": "failed", "error": error}) == recovery.PROVIDER


@pytest.mark.parametrize("error", [SCRIPT, "KeyError: 'title'", "ValueError: Release blocked: beat 503 is black",
                                   "RuntimeError: Azure Speech failed: 512 frames expected",
                                   "RuntimeError: Script rejected by guardrail: it says 'status 500'"])
def test_our_own_faults_are_no_service_out(db, world, error):
    assert recovery.cause_of(db, {"run_id": "r", "status": "failed", "error": error}) == recovery.SCRIPT


def test_a_service_out_is_asked_again_and_never_ends_the_topic_early(db, world):
    from src import notifications
    at, waits = NOW, []
    for _ in range(4):
        run = fail(db, "LLMError: Gemini did not answer", topic="queued", at=at)
        notifications.note_outage(db, run, "Gemini was unavailable")
        row = recovery.note(db, run, at)
        waits.append(datetime.fromisoformat(row["due"]) - at)
        assert "01_topic" in recovery.resting(db, at)
        at = datetime.fromisoformat(row["due"])
        recovery.due_again(db, at)
    assert waits == [timedelta(hours=1), timedelta(hours=6), timedelta(days=1), timedelta(days=1)]


def test_one_failure_is_noted_once_and_its_next_one_counts(db, world):
    run = fail(db, SCRIPT)
    assert recovery.note(db, run, NOW) == recovery.note(db, run, NOW + timedelta(hours=1))
    recovery.sweep(db, NOW + timedelta(hours=1))
    assert recovery.record(db, "01_topic")["n"] == 1


@pytest.mark.parametrize("became", ["published", "scheduled", "rejected", "archived", "in_production", "cancelled"])
def test_a_topic_that_went_on_is_never_put_back(db, world, became):
    recovery.note(db, fail(db, SCRIPT), NOW)
    db.record_topic_status("01_topic", became)
    assert recovery.due_again(db, NOW + timedelta(days=2)) == [] and status(db) == became


def test_a_topic_with_another_run_in_your_hands_is_never_put_back(db, world):
    recovery.note(db, fail(db, SCRIPT), NOW)
    db.create_run("run_other", "01_topic")
    db.update_run("run_other", "pending_approval")
    assert recovery.due_again(db, NOW + timedelta(days=2)) == []


def test_a_topic_you_put_back_or_moved_to_the_front_starts_afresh(db, world):
    recovery.note(db, fail(db, SCRIPT), NOW)
    db.requeue_topic("01_topic")
    recovery.sweep(db, NOW + timedelta(minutes=10))
    assert recovery.record(db, "01_topic") == {}
    recovery.note(db, fail(db, SCRIPT, "02_topic"), NOW)
    db.bump_topic("02_topic")
    assert recovery.record(db, "02_topic") == {}


def test_the_queue_takes_a_topic_that_just_crashed_last(db, world):
    from src.telegram_bot import INTERRUPTED_ERROR
    now = datetime.now(UTC)
    first = db.ranked_topics()[0]["id"]
    recovery.note(db, fail(db, INTERRUPTED_ERROR, first, topic="queued", at=now), now)
    assert db.ranked_topics()[-1]["id"] == first
    autopilot.switch(db, False)
    assert db.ranked_topics()[0]["id"] == first


def test_a_failed_new_version_is_made_again_with_your_reason(db, world):
    run = fail(db, SCRIPT)
    db.set_setting("version-of:" + run, "run_before")
    recovery.note(db, run, NOW)
    assert recovery.due_again(db, NOW + timedelta(days=1)) == []   # never as a fresh video without your words
    start = recovery.direct(db, NOW + timedelta(days=1))
    assert start == {"topic": "01_topic", "version": "run_before"}
    assert autopilot.arguments({"what": "version", **start})["extra"] == [
        "--topic-id", "01_topic", "--regenerate-from", "run_before"]


@pytest.mark.parametrize("became, topic", [("cancelled", "cancelled"), ("pending_approval", "in_production"),
                                           ("regenerate", "in_production"), ("rejected", "rejected")])
def test_a_resumed_run_that_went_on_ends_its_record(db, world, became, topic):
    # review, HIGH 1: the resumed run keeps its id, so its record stood, and the version was made a second time
    from src import notifications
    run = fail(db, "LLMError: Gemini did not answer", topic="queued")
    db.set_setting("version-of:" + run, "run_before")
    notifications.note_outage(db, run, "Gemini was unavailable")
    recovery.note(db, run, NOW)
    later = NOW + timedelta(hours=2)
    assert recovery.direct(db, later)   # due by now
    db.update_run(run, became, error="Cancelled by operator at a stage boundary" if became == "cancelled" else "")
    db.record_topic_status("01_topic", topic, run_id=run)
    assert recovery.direct(db, later) is None   # before the next look, too
    recovery.sweep(db, later)
    assert recovery.record(db, "01_topic") == {}


def test_nothing_is_made_beside_an_open_review_of_its_topic(db, world):
    run = fail(db, SCRIPT)
    db.set_setting("version-of:" + run, "run_before")
    recovery.note(db, run, NOW)
    db.create_run("run_other", "01_topic")
    db.update_run("run_other", "pending_approval")
    assert recovery.direct(db, NOW + timedelta(days=2)) is None


def test_a_rejected_a_cancelled_and_a_documentary_run_are_no_failures(db, world):
    for n, how in enumerate(("rejected", "cancelled", "regenerate"), 1):
        assert recovery.note(db, fail(db, "x", status=how, run=f"r{n}"), NOW) is None
    db.create_run("doc", "02_topic", content_format="deep-dive")
    db.update_run("doc", "failed", error=SCRIPT)
    assert recovery.note(db, "doc", NOW) is None


def test_the_words_of_a_failure_say_what_the_bot_does(db, world):
    run = fail(db, SCRIPT)
    assert topic_disposition(db, run) == "The topic is set aside: restore it from Queue."
    recovery.note(db, run, NOW)
    assert "The bot tries it again by itself, from Tue 05 Jan on." in topic_disposition(db, run)
    autopilot.switch(db, False)   # it does nothing then, and says so
    assert topic_disposition(db, run) == "The topic is set aside: restore it from Queue."


def _item(db, run):
    from src import notifications
    return notifications.post(db, "needs", f"fail:{run}", "Run failed", "why", run=run, replace=True)["push"]


def test_nothing_is_promised_that_only_a_start_by_itself_could_do(db, world, monkeypatch):
    run = fail(db, SCRIPT)
    db.set_setting("version-of:" + run, "run_before")
    recovery.note(db, run, NOW)
    recovery.note(db, fail(db, SCRIPT, "02_topic"), NOW)
    assert "tries it again" in autopilot.words(db, "01_topic")
    monkeypatch.setattr("src.config.ANTHROPIC_API_KEY", "sk-ant-made-up-key-for-this-test")
    monkeypatch.setattr("src.config.CLAUDE_MONTHLY_BUDGET_USD", 0)
    assert autopilot.words(db, "01_topic") == "" and _item(db, run) is True   # so it rings
    assert "tries it again" in autopilot.words(db, "02_topic")   # the daily run takes this one


def test_a_failed_run_rings_only_when_the_bot_does_not_go_on_with_it(db, world):
    from src.telegram_bot import INTERRUPTED_ERROR
    assert _item(db, fail(db, SCRIPT)) is False   # tomorrow by itself
    assert _item(db, fail(db, INTERRUPTED_ERROR, "02_topic", topic="queued")) is False   # before any look noted it
    recovery._keep(db, "03_topic", {"run": "x", "at": "", "cause": recovery.SCRIPT, "sig": "", "n": 4, "total": 4,
                                    "state": recovery.PARKED, "due": "", "tried": ["v96", "v97"]})
    assert _item(db, fail(db, SCRIPT, "03_topic")) is True   # after the last try it is yours
    autopilot.switch(db, False)
    assert _item(db, fail(db, SCRIPT, "01_topic", at=NOW + timedelta(hours=1))) is True   # it does nothing then


def test_a_topic_you_leave_is_not_tried_again(db, world):
    from src.control import make_command_handler
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
    recovery.note(db, fail(db, SCRIPT), NOW)
    recovery.note(db, fail(db, SCRIPT, "02_topic"), NOW)
    text, buttons = handler("v2.self", "")
    taps = [b["callback_data"] for row in buttons for b in row if b["callback_data"].startswith("v2.selfleave:")]
    assert len(taps) == 2 and "Tried again by itself" in text
    recovery.due_again(db, NOW + timedelta(days=1))   # one is back in the queue already
    for tap in taps:
        text, _ = handler(*tap.split(":", 1))
        assert "is left alone" in text
    assert status(db) == status(db, "02_topic") == "failed"
    assert recovery.due_again(db, NOW + timedelta(days=30)) == [] and "Tried again" not in text
    assert "Nothing to leave" in handler(*taps[0].split(":", 1))[0]


def test_a_damaged_record_stops_nothing(db, world):
    db.set_setting("retry:01_topic", "{broken")
    db.set_setting(autopilot.LOG, "[]")
    recovery.sweep(db, NOW)
    assert recovery.records(db) == {} and autopilot.day(db, NOW)["starts"] == []
    assert json.dumps(recovery.record(db, "01_topic")) == "{}"


def test_the_page_and_its_switch(db, world):
    from src.control import make_command_handler
    from src.telegram_ui import SCREENS
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
    text, buttons = handler("v2.self", "")
    assert "Now: <b>on</b>" in text and "You approve every video" in text
    assert "Now: <b>off</b>" in handler("v2.selfset", "off")[0] and not autopilot.active(db)
    assert "Now: <b>on</b>" in handler("v2.selfset", "on")[0]
    assert {"v2.self", "v2.selfset", "v2.selfgo"} <= set(SCREENS)
    assert any(b["callback_data"] == "v2.self:" for row in handler("cstat", "")[1] for b in row)
    assert "Works by itself: 0 of 3 runs today" in handler("cstat", "")[0]
