"""rc101: a Reel that Upload-Post reports as failed may be up. The bot says so, and shows what Upload-Post's own record
says of it before it asks whether to send it again. Whether and how it is sent again is not changed here."""
import json
from types import SimpleNamespace

import pytest

import main
from src import config, posting_view as pv, publisher
from src.db import PipelineDatabase
from src.telegram_ui import long_labels


@pytest.fixture
def desk(tmp_path, monkeypatch):
    db = PipelineDatabase(db_path=tmp_path / "s.db")
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "key-of-a-test")
    monkeypatch.setattr(config, "UPLOAD_POST_USER", "user-of-a-test")
    topic = db.list_all_topics()[0]["id"]
    db.create_run("r", topic)
    db.update_run("r", "failed", master_video_path=tmp_path / "m.mp4")
    db.record_publication(topic, "r", "upload-post", "failed", {"error": "x"})
    d = SimpleNamespace(db=db, asked=[], answers={}, fault=None, going=[])

    def get(url, headers=None, params=None, timeout=None):
        assert url.endswith("/uploadposts/history")
        d.asked.append(params["request_id"])
        if d.fault:
            raise d.fault
        body = {"history": d.answers.get(params["request_id"], []), "in_progress": d.going}
        return SimpleNamespace(status_code=200, text=json.dumps(body), json=lambda: body)
    monkeypatch.setattr(publisher.requests, "get", get)
    monkeypatch.setattr(publisher.requests, "post", lambda *a, **k: pytest.fail("nothing is sent"))
    return d


def _item(platform, ok, rid="r", url=""):
    return {"platform": platform, "success": ok, "request_id": rid, "post_url": url}


def _yes(rows):
    return [b["text"] for row in rows for b in row if b["callback_data"].startswith("retryreel:")]


def test_a_platform_the_record_shows_as_posted_is_not_offered(desk):
    desk.answers["r"] = [_item("facebook", True, url="https://facebook.com/reel/1"), _item("instagram", False),
                         _item("youtube", True), _item("instagram", True, rid="another")]
    text, rows = pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert "Look at the Page and Instagram first" in text
    assert "• Facebook: posted, https://facebook.com/reel/1" in text and "• Instagram: failed" in text
    assert "YouTube" not in text.split("Upload-Post&#x27;s record")[-1] and desk.asked == ["r"]
    assert "sent again now to Instagram only" in text and _yes(rows) == ["✅ Yes, to Instagram"]
    assert long_labels(rows) == []
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = desk.db
    assert c._reel_failed_platforms("r") == (["instagram"], 0)      # and the retry itself sends it nowhere else


def test_with_nothing_left_it_says_so_and_offers_nothing(desk):
    desk.answers["r"] = [_item("facebook", True, url="https://facebook.com/reel/1"), _item("instagram", True)]
    text, rows = pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert "not offered" in text and _yes(rows) == []
    assert "shows it posted on Facebook and Instagram, so nothing is left to retry" in text
    assert "https://facebook.com/reel/1" in text and "no link given" in text


def test_one_that_is_still_being_uploaded_is_not_sent_again_now(desk):
    desk.going = [_item("facebook", None)]
    text, rows = pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert _yes(rows) == [] and "still uploading it to Facebook. Look again in a few minutes" in text
    desk.going = []
    assert _yes(pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))[1]) == ["✅ Yes, to both"]


def test_a_yes_to_both_no_longer_counts_once_the_record_shows_one_of_them(desk):
    bound = pv.action_binding(desk.db, "retryreel", desk.db.run_key("r"))
    desk.answers["r"] = [_item("facebook", True)]
    pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert pv.action_binding(desk.db, "retryreel", desk.db.run_key("r")) != bound


def test_a_retrys_own_upload_is_looked_up_too_and_posted_counts_over_failed(desk):
    topic = desk.db.get_run("r")["topic_id"]
    desk.db.record_publication(topic, "r", "reel-retry", "failed", {
        "retry": "retry1-facebook", "platforms": ["facebook"]})
    desk.answers = {"r": [_item("facebook", False)],
                    "r-retry1-facebook": [_item("facebook", True, "r-retry1-facebook", "https://facebook.com/reel/2")]}
    said, going = pv.reel_record(desk.db, "r")
    assert desk.asked == ["r", "r-retry1-facebook"] and "Facebook: posted, https://facebook.com/reel/2" in said
    assert going == set() and pv.on_record(desk.db, "r") == {"facebook": "https://facebook.com/reel/2"}
    desk.fault = publisher.requests.Timeout("slow")                            # what was seen once stays
    assert "Facebook: posted" in pv.reel_record(desk.db, "r")[0]


@pytest.mark.parametrize("fault, says", [(publisher.requests.Timeout("slow"), "could not be read now"),
                                         (None, "names no post of it")])
def test_a_record_without_an_answer_says_that_and_still_asks(desk, fault, says):
    desk.fault = fault
    text, rows = pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert says in text and "Look at the Page and Instagram first" in text
    assert any(b["callback_data"].startswith("retryreel:") for row in rows for b in row)


def test_a_fault_of_the_look_never_keeps_the_question_from_being_asked(desk, monkeypatch):
    monkeypatch.setattr(pv, "reel_record", lambda *a: 1 / 0)
    text, rows = pv.confirm_action(desk.db, "retryreel", desk.db.run_key("r"))
    assert "could not be read now" in text and len(rows) == 2


def test_other_questions_look_nothing_up(desk):
    pv.confirm_action(desk.db, "npqueue", desk.db.run_key("r"))
    assert desk.asked == []


def test_a_failed_upload_is_never_called_nothing_posted():
    source = open(main.__file__, encoding="utf-8").read()
    at = source.index("❌ <b>Publish failed</b>")
    assert 'LOOK_FIRST} " if "upload-post:" in' in source[at:at + 700]
    assert "Look at the Page and Instagram first" in pv.LOOK_FIRST
