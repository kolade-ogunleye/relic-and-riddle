"""rc100: what a receipt says is read from its own channel and its own day (an independent review of the publications
table, 27 December 2026)."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.topic_policy import TOO_CLOSE
from tests.test_qf73_topic_bank import sensitive_db  # noqa: F401 - a fixture
from tests.test_reel_followers_kept import co  # noqa: F401 - the coordinator fixture

MASKS = [("facebook:cover", "failed", {"error": "Please retry your request later"}),
         ("facebook:captions", "failed", {"error": "Please retry your request later"}),
         ("youtube:thumbnail", "failed", {"error": "quota: retry tomorrow"}),
         ("youtube-shorts", "failed", {"error": "no", "retry_of": "first"}),
         ("youtube-shorts", "published", {"retry_of": "first"})]


@pytest.mark.parametrize("channel, status, said", [("", "", {}), *MASKS])
def test_an_unknown_reel_retry_is_never_sent_again_whatever_receipt_came_after(co, tmp_path, monkeypatch,  # noqa: F811
                                                                               channel, status, said):
    db, sent = co.db, []
    topic = db.get_run(co.run_id)["topic_id"]
    still = tmp_path / co.run_id / "cover.jpg"
    db.update_run(co.run_id, "failed", thumbnail_cover_path=still, thumbnail_grid_path=still)
    db.record_publication(topic, co.run_id, "upload-post", "failed", {"error": "HTTP 500"})
    db.record_publication(topic, co.run_id, "reel-retry", "unknown", {"retry": "retry1-instagram",
                                                                      "platforms": ["instagram"]})
    if channel:
        db.record_publication(topic, co.run_id, channel, status, said)
    co.publisher = SimpleNamespace(build_envelope=lambda *a, platforms=None: {"platforms": platforms},
                                   publish_reel=lambda envelope, dry_run=False: sent.append(envelope) or {
                                       "status": "published", "post_urls": {}})
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    monkeypatch.setattr(co, "_binding_problem", lambda *a, **k: "")
    assert "outcome is unknown" in co.retry_reel(co.run_id) and sent == []


# ------------------------------------------------------------------ B: an answer has the day of the upload it is about
def _receipt(db, run_id, channel, status, said, days_ago):
    db.record_publication("0", run_id, channel, status, said)
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)",
                     ((datetime.now(UTC) - timedelta(days=days_ago)).isoformat(),))


ANSWERS = {   # the attempt's own receipt, then the answer's
    "it posted": (("upload-post", "unknown", {}), ("manual-confirmation", "published", {"confirmed_by": "human"})),
    "it raised, it posted": (("coordinator", "unknown", {}),
                             ("manual-confirmation", "published", {"confirmed_by": "human"})),
    "it's on YouTube": (("youtube-shorts", "unknown", {"request_id": "a"}),
                        ("youtube-shorts", "published", {"request_id": "a", "confirmed_by": "operator"})),
    "the status, looked at again": (("youtube-shorts", "failed", {"request_id": "a"}),
                                    ("youtube-shorts", "published", {"request_id": "a",
                                                                     "confirmed_by": "status-recheck"})),
    "taken back": (("youtube-shorts", "unknown", {"request_id": "a"}),
                   ("youtube-shorts", "unknown", {"request_id": "a", "undid": 3}))}


@pytest.mark.parametrize("which", list(ANSWERS))
def test_an_answer_today_about_an_old_upload_leaves_tomorrow_free(sensitive_db, which):  # noqa: F811
    db, (attempt, answer) = sensitive_db, ANSWERS[which]
    db.update_run("r0", "published")
    _receipt(db, "r0", *attempt, days_ago=6)
    _receipt(db, "r0", *answer, days_ago=0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""


@pytest.mark.parametrize("which", list(ANSWERS))
def test_an_answer_about_yesterdays_upload_or_one_nobody_recorded_still_counts(sensitive_db, which):  # noqa: F811
    db, (attempt, answer) = sensitive_db, ANSWERS[which]
    db.update_run("r0", "published")
    _receipt(db, "r0", *answer, days_ago=0)                       # no attempt on record: its own day, as before
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE
    with db._conn() as conn:
        conn.execute("DELETE FROM publications")
    _receipt(db, "r0", *attempt, days_ago=1)
    _receipt(db, "r0", *answer, days_ago=0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE


def test_another_surfaces_attempt_does_not_date_the_answer_and_a_sent_retry_is_a_new_post(sensitive_db):  # noqa: F811
    db = sensitive_db
    db.update_run("r0", "published")
    _receipt(db, "r0", "upload-post", "unknown", {}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "b", "confirmed_by": "operator"}, 0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE
    with db._conn() as conn:
        conn.execute("DELETE FROM publications")
    _receipt(db, "r0", "youtube-shorts", "unknown", {"request_id": "a"}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "c", "confirmed_by": "retry"}, 0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE


def test_the_answered_retry_of_a_process_that_died_has_the_day_it_was_sent(sensitive_db):  # noqa: F811
    db, sent = sensitive_db, (datetime.now(UTC) - timedelta(days=6)).isoformat()
    db.update_run("r0", "publish_unknown")
    _receipt(db, "r0", "upload-post", "unknown", {}, 7)
    assert db.settle_upload_answer("r0", posted=False)["settled"]
    assert db.choose_not_posted("r0", db.CHOICE_RETRYING, retry={"n": 1, "platforms": ["instagram"]}) is None
    with db._conn() as conn:
        conn.execute("UPDATE settings SET updated_at = ? WHERE key = ?", (sent, db.RETRY_CLAIM_PREFIX + "r0"))
    assert db.answer_retry("r0", 1, posted=True) is None
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""
