"""The safety of Undo, on the review of rc93 (the tests of test_ui02 and test_ops1 went with their cards; the rules
stay): it works until the worker acts and never after, and the worker waits for its time to be over. Each test names the
guard it holds; taking that guard out makes it fail."""

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config
from src.db import REVIEW_CLAIM_PREFIX, UNDONE_BY
from tests.test_rc92_safe_approval import APPROVE, UNDO, Chat
from tests.test_ui01e_review_panel import answers
from tests.test_ui01e_review_panel import clean_chat as clean_chat  # the fixture


@pytest.fixture
def approved(db, tmp_path, monkeypatch):
    """A review approved on its card, its Undo running."""
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10)
    c = Chat(db, tmp_path, monkeypatch, "one")
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved"
    c.after(4)
    return c


def undo(c):
    """A tap on the Undo as the card had it."""
    c.tap(f"{UNDO}:{c.db.run_key('one')}:{c.db.get_approval('one')['revision']:x}")
    c.bot.drain()
    return answers(c.fake)[-1]


def decided_ago(c, minutes):
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    with c.db._conn() as conn:
        conn.execute("UPDATE approvals SET decision_timestamp=? WHERE run_id='one'", (at.isoformat(),))
    return at.timestamp()


# ------------------------------------------------------------------------------------ until when, and what stops it
@pytest.mark.parametrize(("minutes", "works"), [(9, True), (11, False)])
def test_undo_works_inside_its_time_and_not_after(approved, minutes, works):
    decided_ago(approved, minutes)
    said = undo(approved)
    assert (approved.decision("one") == "pending") is works
    assert ("Approval undone" in said) is works and ("10 minutes have passed" in said) is not works


def test_undo_is_refused_once_the_worker_claimed_the_decision(approved, db):
    db.set_setting(REVIEW_CLAIM_PREFIX + "one", db.get_approval("one")["decision_timestamp"])
    assert "Too late to undo" in undo(approved) and approved.decision("one") == "approved"


@pytest.mark.parametrize("status", ["published", "publishing", "publish_unknown", "scheduled"])
def test_undo_is_refused_once_the_run_went_on(approved, db, status):
    db.update_run("one", status)
    assert "undone. The review" not in undo(approved) and approved.decision("one") == "approved"


@pytest.mark.parametrize(("status", "works"), [("waiting", False), ("blocked", False), ("posting", False),
                                               ("published", False), ("unknown", False), ("cancelled", True)])
def test_undo_is_refused_while_anything_of_it_is_booked_or_posted(approved, db, status, works):
    db.add_scheduled_post("one", "carousel", datetime.now(UTC).isoformat(), [], status=status)
    undo(approved)
    assert (approved.decision("one") == "pending") is works


@pytest.mark.parametrize("status", ["published", "unknown"])
def test_undo_is_refused_when_a_platform_has_it(approved, db, status):
    with db._conn() as conn:
        conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, created_at) VALUES (?, 'one', "
                     "'instagram', ?, ?)", (db.get_run("one")["topic_id"], status, datetime.now(UTC).isoformat()))
    undo(approved)
    assert approved.decision("one") == "approved"


def test_undo_never_reopens_another_decision_or_another_delivery(approved, db):
    approval = db.get_approval("one")
    mid, revision = approval["telegram_message_id"], approval["revision"]
    for wrong in (("rejected", mid, revision), ("approved", mid + 1, revision), ("approved", mid, revision + 1),
                  ("regenerate", mid, revision)):
        assert not db.undo_review_decision("one", wrong[0], wrong[1], 600, revision=wrong[2])
    assert approved.decision("one") == "approved"
    assert db.undo_review_decision("one", "approved", mid, 600, revision=revision)


def test_a_new_version_that_was_ordered_cannot_be_undone(db, tmp_path, monkeypatch):
    c = Chat(db, tmp_path, monkeypatch, "one")
    c.after(4).tap("rvg")
    c.after(4).tap("rvn")
    assert c.decision("one") == "regenerate"
    c.after(4)
    undo(c)
    assert c.decision("one") == "regenerate"


def test_undo_with_its_time_switched_off_says_so(approved, monkeypatch):
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 0)
    assert undo(approved) == "Nothing was undone: Undo is turned off." and approved.decision("one") == "approved"


# ------------------------------------------------------------------------------------ the worker's side
@pytest.fixture
def worker(monkeypatch):
    """main's clock: each sleep moves it on, `at` runs an act once its second has come."""
    w = SimpleNamespace(now=time.time(), slept=0.0, at=None)

    def sleep(seconds):
        w.now, w.slept = w.now + seconds, w.slept + seconds
        if w.at and w.slept >= w.at[0]:
            act, w.at = w.at[1], None
            act()
    monkeypatch.setattr(main, "_undo_clock", lambda: w.now)
    monkeypatch.setattr(main, "_undo_sleep", sleep)
    return w


def decide(c):
    """The coordinator's own wait and act on this review (_decide_review): what it did, and when."""
    c.bot.wait_for_decision = lambda run_id, seconds, **kw: c.db.get_approval(run_id)["decision"]
    me = SimpleNamespace(db=c.db, telegram_bot=c.bot, _approval_window=lambda: 60,
                         REVIEW_ACTED_PREFIX=main.PipelineCoordinator.REVIEW_ACTED_PREFIX,
                         _refused_for_good=main.PipelineCoordinator._refused_for_good)
    acted = []
    return main.PipelineCoordinator._decide_review(me, "one", lambda d: acted.append(d) or {"booked": True}), acted


def test_the_worker_claims_only_after_the_undo_time(approved, db, worker):
    worker.now = decided_ago(approved, 0)
    seen = []
    worker.at = (590, lambda: seen.append(db.get_setting(REVIEW_CLAIM_PREFIX + "one")))
    assert main.undone_before_acting(db, "one", "approved", approved.bot) is False
    assert abs(worker.slept - 600) < 3 and seen == [None] and db.get_setting(REVIEW_CLAIM_PREFIX + "one")


def test_an_undo_while_the_worker_waits_stops_it(approved, db, worker):
    worker.now = decided_ago(approved, 0)
    worker.at = (300, lambda: undo(approved))
    assert main.undone_before_acting(db, "one", "approved", approved.bot) is True
    assert approved.decision("one") == "pending" and worker.slept < 310
    assert not db.get_setting(REVIEW_CLAIM_PREFIX + "one")


def test_an_undo_between_the_wait_and_the_claim_still_wins(approved, db, worker, monkeypatch):
    """The claim and the Undo are single writes: the worker reads the decision once more after its claim."""
    worker.now = decided_ago(approved, 9.9) + 11 * 60
    real = db.set_setting

    def claim(key, value):
        if key.startswith(REVIEW_CLAIM_PREFIX):
            approval = db.get_approval("one")
            assert db.undo_review_decision("one", "approved", approval["telegram_message_id"], 600)
        return real(key, value)
    monkeypatch.setattr(db, "set_setting", claim)
    assert main.undone_before_acting(db, "one", "approved", approved.bot) is True
    assert approved.decision("one") == "pending"


def test_the_worker_acts_once_and_only_after_the_undo_time(approved, db, worker):
    worker.now = decided_ago(approved, 0)
    out, acted = decide(approved)
    assert out == ("approved", {"booked": True}) and acted == ["approved"] and abs(worker.slept - 600) < 3
    assert "Too late to undo" in undo(approved) and approved.decision("one") == "approved"


def test_a_decision_long_past_is_acted_on_at_once(approved, db, worker):
    decided_ago(approved, 30)
    assert main.undone_before_acting(db, "one", "approved", approved.bot) is False and worker.slept == 0


# ------------------------------------------------------------------------------------ the time an Undo gives back
def test_an_undo_after_the_review_closed_leaves_time_to_decide(approved, db):
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET expires_at=? WHERE run_id='one'", (time.time() - 1,))
    undo(approved)
    assert db.get_approval("one")["expires_at"] >= time.time() + 595


def _the_wait_ends(c, monkeypatch, timeout, act=None):
    """The review's wait on a clock of its own: when it ended."""
    clock = {"t0": time.time(), "m0": time.monotonic(), "dt": 0.0, "n": 0}

    def sleep(seconds):
        clock["dt"], clock["n"] = clock["dt"] + max(seconds, 1), clock["n"] + 1
        if act and clock["n"] == 3:
            act()
    monkeypatch.setattr("src.telegram_bot.time", SimpleNamespace(
        time=lambda: clock["t0"] + clock["dt"], monotonic=lambda: clock["m0"] + clock["dt"], sleep=sleep,
        strftime=time.strftime, localtime=time.localtime))
    c.bot.background_polling = True
    monkeypatch.setattr(c.bot, "cleanup_transient_messages", lambda: None)
    monkeypatch.setattr(c.bot, "timeout_notice", lambda run_id: None)
    c.bot.review.remind = lambda *a: None
    assert c.bot.wait_for_decision("one", timeout, poll_interval=60) == "timeout"
    return clock["t0"] + clock["dt"]


def test_after_an_undo_the_review_closes_when_its_answer_and_its_card_said(approved, db, monkeypatch):
    """Review 4: the answer named one time, the wait moved it to the next morning, the card showed a third."""
    from src.review_card import moment
    closes = time.time() + 2 * 3600
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET expires_at=? WHERE run_id='one'", (closes,))
    said = undo(approved)
    given = db.get_approval("one")["expires_at"]
    assert abs(given - closes) < 10
    until = moment(datetime.fromtimestamp(given, UTC), brief=True)
    assert f"open until {until}." in said
    from tests.test_ui01e_review_panel import caption
    assert f"Decide by {until}" in caption(approved.fake, approved.bot.review.board())
    assert abs(_the_wait_ends(approved, monkeypatch, 20 * 3600) - given) < 70       # not 20 hours later
    assert abs(db.get_approval("one")["expires_at"] - given) < 1


@pytest.mark.parametrize("during", [False, True])
def test_a_review_delivered_again_after_an_undo_waits_its_own_window(approved, db, monkeypatch, during):
    approved.bot.approval_window = lambda: 1800
    undo(approved)

    def again():
        db.record_approval("one", db.get_run("one")["topic_id"])   # a delivery without a window: a day's placeholder
    if not during:
        again()
        assert db.get_approval("one")["decided_by"] != UNDONE_BY
    started = time.time()
    with db._conn() as conn:
        given = conn.execute("SELECT expires_at FROM approvals WHERE run_id='one'").fetchone()[0]
    ended = _the_wait_ends(approved, monkeypatch, 1800, again if during else None)
    assert ended - started <= (max(given - started, 0) + 1900 if during else 1900)


def test_an_undo_gives_back_no_more_than_a_review_may_have(approved, db, monkeypatch):
    monkeypatch.setattr("src.post_schedule.review_seconds", lambda now: 1200)
    undo(approved)
    assert db.get_approval("one")["expires_at"] <= time.time() + 1205
