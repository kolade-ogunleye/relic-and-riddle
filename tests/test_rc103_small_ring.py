"""rc103: no false "Review: open it again". Production, 28 December 2026: the approval is stored some 25 seconds before
the files and the posting copy it binds; the notices were brought up to date in between and rang for a fine review."""
import time

from src import notice_conditions, notifications, review_state
from tests.test_ui01b_dashboard_in_place import make_bot

REVIEWS = notice_conditions.PREFIX + "reviews"


def item(db, now=None):
    notice_conditions.sync(db, now)
    return next((i for i in notifications.open_items(db) if i["dedupe_key"] == REVIEWS), None)


def a_run(db, tmp_path):
    topic = db.list_all_topics()[-1]["id"]
    db.create_run("new_run", topic)
    for name in ("master.mp4", "thumbnail_cover.jpg"):
        (tmp_path / name).write_bytes(b"x")
    payload = {"topic_id": topic, "title": "A title", "narration_script": "It stood there."}
    db.update_run("new_run", "pending_approval", master_video_path=str(tmp_path / "master.mp4"), script_payload=payload)
    return payload


def deliver(db, monkeypatch, tmp_path, during):
    bot, _ = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot.review, "deliver", lambda *a, **k: during())
    payload = a_run(db, tmp_path)
    return bot.send_approval_request(tmp_path / "master.mp4", tmp_path / "thumbnail_cover.jpg", payload, "new_run")


def test_nothing_rings_while_the_review_is_put_on_record(db, monkeypatch, tmp_path):
    seen = []

    def during():
        assert db.get_approval("new_run")["decision"] == "pending"
        seen.append(item(db))
        return True
    assert deliver(db, monkeypatch, tmp_path, during) is True
    assert seen == [None]
    assert item(db)                       # the delivery is over: it is named at the next look


def test_a_review_that_a_crash_left_unbound_still_says_so(db, monkeypatch, tmp_path):
    make_bot(db, monkeypatch)
    a_run(db, tmp_path)
    db.set_setting(review_state.RECORDING + "new_run", str(time.time()))   # as a process that died leaves it
    db.record_approval("new_run", db.get_run("new_run")["topic_id"])
    assert item(db) is None
    late = time.time() - review_state.RECORDS_WITHIN - 1
    db.set_setting(review_state.RECORDING + "new_run", str(late))
    assert "open it again" in item(db)["title"]


def test_a_delivery_that_fails_is_said_at_once(db, monkeypatch, tmp_path):
    def during():
        raise OSError("disk")
    assert deliver(db, monkeypatch, tmp_path, during) is None
    assert "open it again" in item(db)["title"]


def test_another_review_is_still_named_meanwhile(db, monkeypatch, tmp_path):
    from tests.test_ui01b_dashboard_in_place import a_pending_review
    a_pending_review(db, tmp_path, "older")

    def during():
        found = item(db)
        assert found and found["run_id"] == "older" and "reviews for you" not in found["title"]
        return True
    assert deliver(db, monkeypatch, tmp_path, during) is True
