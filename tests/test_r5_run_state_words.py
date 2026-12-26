"""A run's Details says its real state (r5 small fixes, item 8; 2026-12-19).

The notifications panel's "Closed, not decided" item opens the run's Details (chist:<run>), which said "Waiting for
you":
a review whose window passed keeps its run "pending_approval" (QF-70: a stale review is never failed), and Details
read only the run's status (control.STATUS_WORDS). Status and Reviews read the review itself (control.reviews_waiting:
pending, or timed out). Details, Status's recent runs and History now read the same state (control.run_state_word),
swept over every run status and every review state."""
import html
from datetime import UTC, datetime, timedelta

import pytest

from src import control
from src.db import REVIEW_STALE_PREFIX

REVIEW_STATES = ["none", "pending", "stale", "timeout", "approved", "rejected"]


def _run(db, status, review):
    run_id = f"r_{status}_{review}"
    db.create_run(run_id, "01_topic")
    db.update_run(run_id, status)
    if review != "none":
        db.record_approval(run_id, "01_topic")
        if review == "stale":
            # yesterday by the real clock, which reads it: a fixed date left TIMEOUT_HOLD_DAYS on 26 December
            db.set_setting(REVIEW_STALE_PREFIX + run_id, (datetime.now(UTC) - timedelta(days=1)).isoformat())
        elif review != "pending":
            with db._conn() as conn:
                conn.execute("UPDATE approvals SET decision = ? WHERE run_id = ?", (review, run_id))
    return run_id


def _details_word(db, run_id):
    text, _ = control.history_details(db, run_id)
    return text.split("\n")[1].split(" · Run ID")[0]


def _status_word(db, run_id):
    """The word on Status's "Recent runs" line of the run."""
    tail = " · " + html.escape(db.run_label(run_id))
    recent = control.status_text(db, None).split("<b>Recent runs</b>\n", 1)[1]
    line = next(ln for ln in recent.split("\n") if ln.endswith(tail))
    return line.split(" ", 1)[1].removesuffix(tail)


@pytest.mark.parametrize("review", REVIEW_STATES)
@pytest.mark.parametrize("status", sorted(control.STATUS_WORDS))
def test_details_says_the_runs_real_state_as_status_and_reviews_read_it(db, status, review):
    run_id = _run(db, status, review)
    pending, timed_out = control.reviews_waiting(db), db.timed_out_reviews()   # what Status and Reviews list
    word = _details_word(db, run_id)
    if run_id in {r["run_id"] for r in timed_out}:
        assert word == "Closed, not decided"               # as the panel's "⏰ Review timed out" item and Status say
    elif run_id in {r["run_id"] for r in pending} and status == "pending_approval":
        assert word == "Waiting for you"
    else:
        assert word != "Waiting for you"                 # nothing waits for you unless Reviews lists it
    if status == "pending_approval" and review == "none":   # no review in the chat yet: Reviews lists nothing
        assert word == "Review not delivered yet"
    if status == "pending_approval" and review in ("approved", "rejected"):
        assert word.startswith(review.capitalize()) and "being carried out" in word
    assert _status_word(db, run_id) == word              # Status's recent runs say the same


def test_a_timed_out_reviews_details_never_says_waiting_for_you(db):
    """The production case: the "Closed, not decided" item's Details."""
    run_id = _run(db, "pending_approval", "stale")
    assert run_id in {r["run_id"] for r in db.timed_out_reviews()}
    assert _details_word(db, run_id) == "Closed, not decided"
    assert _status_word(db, run_id) == "Closed, not decided"



def _status_icon(db, run_id):
    """The icon on Status's "Recent runs" line of the run."""
    tail = " · " + html.escape(db.run_label(run_id))
    recent = control.status_text(db, None).split("<b>Recent runs</b>\n", 1)[1]
    return next(ln for ln in recent.split("\n") if ln.endswith(tail)).split(" ", 1)[0]


# r5 review F6: Status's icon read the run's status (pending_approval's 🎬) beside the state word ("Closed, not
# decided",
# "Approved, being carried out"). It reads the same state as the word: each word has one icon, the one its state has.
STATE_ICONS = {"Closed, not decided": "⌛", "Approved, being carried out": "👍", "Rejected, being carried out": "✖",
               "Waiting for you": "🎬", "Review not delivered yet": "🎬"}


@pytest.mark.parametrize("review", REVIEW_STATES)
def test_statuss_icon_follows_the_state_word(db, review):
    run_id = _run(db, "pending_approval", review)
    word = _status_word(db, run_id)
    assert _status_icon(db, run_id) == STATE_ICONS[word], (word, _status_icon(db, run_id))


@pytest.mark.parametrize("status", sorted(control.STATUS_WORDS))
def test_a_runs_icon_and_word_say_one_state_whatever_its_status(db, status):
    run_id = _run(db, status, "timeout")
    word, icon = _status_word(db, run_id), _status_icon(db, run_id)
    assert (word == "Closed, not decided") == (icon == "⌛"), (status, word, icon)
