"""rc100: a Reel is never sent again to a platform that has it, whichever publisher took it. The real MetaPublisher with
its three publishers; only the HTTP requests are fake."""
import json
import re
from types import SimpleNamespace

import pytest
import requests

from src import config, control, notice_conditions, posting_view, publisher
from src.posting_view import posting_episode, reel_failed_platforms, reel_unsure, where_unsure
from tests import test_reel_followers_kept

co = test_reel_followers_kept.co   # its fixture


class Web:
    """Upload-Post and the Graph API: `upload_post` answers its upload, `finish` the request that posts directly."""

    def __init__(self):
        self.upload_post = lambda platforms: (400, {"success": False, "message": "caption is not allowed"})
        self.finish = lambda: (200, {"success": True, "id": "ig-1"})
        self.sent, self.posted = [], []

    def _said(self, answer):
        status, body = answer
        return SimpleNamespace(status_code=status, ok=status < 400, json=lambda: body, text=json.dumps(body))

    def post(self, url, data=None, **_):
        platforms = [v for k, v in data if k == "platform[]"]
        self.sent.append(("upload-post", *platforms))
        return self._said(self.upload_post(platforms))

    def request(self, method, url, data=None, **_):
        said = data if isinstance(data, dict) else {}
        if said.get("upload_phase") == "finish" or url.endswith("/media_publish"):
            where = "facebook" if said.get("upload_phase") else "instagram"
            answer = self.finish()
            self.sent.append(("direct", where))
            if answer[0] < 400:
                self.posted.append(where)
            return self._said(answer)
        if method == "GET":
            return self._said((200, {"status_code": "FINISHED", "status": {
                "video_status": "ready", "uploading_phase": {"status": "complete"},
                "processing_phase": {"status": "complete"}}}))
        return self._said((200, {"id": "c-1", "video_id": "fb-1"}))


@pytest.fixture
def desk(co, tmp_path, monkeypatch):
    """The episode with its Reel failed, the real publishers on a fake web, and the buttons' own handler."""
    db, web = co.db, Web()
    monkeypatch.setattr(publisher.requests, "post", web.post)
    monkeypatch.setattr(publisher.requests, "request", web.request)
    pubs = [publisher.UploadPostPublisher("k", "u", "https://up.test", "1", poll_interval=0),
            publisher.InstagramGraphPublisher("t", "2", "v1", poll_interval=0),
            publisher.FacebookPageReelsPublisher("t", "3", "v1", poll_interval=0)]
    for cls in {type(p) for p in pubs}:
        monkeypatch.setattr(cls, "configured", lambda self: True)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    co.publisher = publisher.MetaPublisher(db, pubs)
    video, cover = tmp_path / co.run_id / "master.mp4", tmp_path / co.run_id / "cover.jpg"
    video.write_bytes(b"v")
    cover.write_bytes(b"c")
    topic = db.get_run(co.run_id)["topic_id"]
    db.update_run(co.run_id, "failed", master_video_path=video, thumbnail_cover_path=cover, thumbnail_grid_path=cover)
    db.update_scheduled_post(co.reel, "failed", detail={"error": "HTTP 400"})

    def envelope(run_id, *_, platforms=None):
        return {"run_id": run_id, "topic_id": topic, "platforms": platforms or ["facebook", "instagram"],
                "metadata": {"title": "T", "caption": "C", "first_comment": "", "is_ai_generated": True},
                "media": {"video_path": str(video), "thumbnail_path": str(cover)}}
    monkeypatch.setattr(co.publisher, "build_envelope", envelope)
    monkeypatch.setattr(co.publisher, "voice_gate", lambda *a: {"blocked": False, "licensed": True})
    monkeypatch.setattr(co.publisher, "voice_posted", lambda *a, **k: "")
    monkeypatch.setattr("src.content_ledger.record_published", lambda *a, **k: None)
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    for name, said in (("_binding_problem", ""), ("_book_followers", []), ("_facebook_finishing", None),
                       ("_receipt_settled", None), ("_reel_credits_line", "")):
        monkeypatch.setattr(co, name, lambda *a, said=said, **k: said)
    handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions={"retryreel": co.retry_reel})
    return SimpleNamespace(co=co, db=db, web=web, run_id=co.run_id, envelope=envelope, video=video, handle=handle,
                           key=db.run_key(co.run_id), topic=topic)


def _failed(desk, platforms=("facebook", "instagram")):
    desk.db.record_publication(desk.topic, desk.run_id, "upload-post", "failed", {"error": "400",
                                                                                  "platforms": list(platforms)})


def _answers(desk):
    text, rows = posting_episode(desk.db, desk.run_id)
    return text, [b["callback_data"] for row in rows for b in row
                  if re.match(r"rpok|rpno|retryreelask", b.get("callback_data", ""))]


def _retry_row(desk):
    return [p for p in desk.db.list_publications(desk.run_id) if p["channel"] == "reel-retry"][-1]


@pytest.mark.parametrize("platforms", [["facebook"], ["instagram"], ["facebook", "instagram"]])
def test_a_retry_that_went_out_through_the_fallback_is_never_sent_again(desk, platforms):
    """Upload-Post refuses and the platform's own API posts: rows retry published, upload-post failed, direct
    published, in that order."""
    _failed(desk, platforms)
    assert "posted" in desk.co.retry_reel(desk.run_id)
    assert [p["channel"] for p in desk.db.list_publications(desk.run_id)][1:3] == ["reel-retry", "upload-post"]
    assert sorted(desk.web.posted) == platforms and reel_failed_platforms(desk.db, desk.run_id) == ([], 1)
    sent = list(desk.web.sent)
    assert "nothing to retry" in desk.co.retry_reel(desk.run_id) and desk.web.sent == sent


def test_a_first_post_that_went_out_through_the_fallback_is_never_sent_again(desk):
    assert desk.co.publisher.publish_reel(desk.envelope(desk.run_id))["status"] == "published"
    assert sorted(desk.web.posted) == ["facebook", "instagram"]
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == []
    assert "nothing to retry" in desk.co.retry_reel(desk.run_id) and len(desk.web.posted) == 2


def test_a_fallback_that_reached_one_of_two_leaves_only_the_other(desk):
    _failed(desk)
    answers = iter([(200, {"id": "ig-1"}), (400, {"error": {"message": "no"}})])
    desk.web.finish = lambda: next(answers)
    said = desk.co.retry_reel(desk.run_id)
    assert "re-sent to instagram" in said and "Not on facebook" in said
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 1)


def test_a_retry_that_reached_one_of_two_is_known_and_only_the_other_is_sent_again(desk):
    _failed(desk)
    desk.web.upload_post = lambda platforms: (200, {"success": True, "results": {
        "facebook": {"success": True, "post_url": "https://f/1"}, "instagram": {"success": False, "error": "ratio"}}})
    desk.co.retry_reel(desk.run_id)
    assert _retry_row(desk)["status"] == "published" and desk.db.open_retry(desk.run_id) is None
    assert reel_failed_platforms(desk.db, desk.run_id) == (["instagram"], 1)
    desk.web.upload_post = lambda platforms: (200, {"success": True, "results": {
        p: {"success": True, "post_url": "https://i/1"} for p in platforms}})
    desk.co.retry_reel(desk.run_id)
    assert desk.web.sent[-1] == ("upload-post", "instagram") and reel_failed_platforms(desk.db, desk.run_id) == ([], 2)


# ---------------------------------------------------------------------------- nothing was sent, or nobody knows
def test_a_missing_file_is_a_failure_and_not_an_unknown_post(desk):
    _failed(desk)
    desk.video.unlink()
    said = desk.co.retry_reel(desk.run_id)
    assert "nothing was sent" in said and desk.web.sent == []
    assert _retry_row(desk)["status"] == "failed" and desk.db.open_retry(desk.run_id) is None


def test_a_check_that_breaks_before_the_first_publisher_is_a_failure(desk, monkeypatch):
    _failed(desk)
    monkeypatch.setattr(desk.co.publisher, "voice_gate", lambda *a: json.loads("not a record"))
    assert "nothing was sent" in desk.co.retry_reel(desk.run_id)
    assert _retry_row(desk)["status"] == "failed" and desk.web.sent == []


def test_a_file_that_goes_after_one_publisher_refused_is_a_failure_too(desk, monkeypatch):
    _failed(desk)
    real = desk.web.upload_post
    monkeypatch.setattr(publisher.UploadPostPublisher, "publish", lambda self, envelope: (
        publisher._goes_out(), desk.video.unlink(), real([]), (_ for _ in ()).throw(publisher.PublishFailed("400"))))
    desk.co.retry_reel(desk.run_id)
    assert _retry_row(desk)["status"] == "failed" and desk.web.posted == []


def test_what_breaks_after_the_request_or_after_a_post_stays_unknown(desk, monkeypatch):
    def breaks(platforms):
        raise RuntimeError("the connection's own error")
    _failed(desk)
    desk.web.upload_post = breaks
    with pytest.raises(RuntimeError):
        desk.co.retry_reel(desk.run_id)
    assert _retry_row(desk)["status"] == "unknown"


def test_a_file_that_goes_after_a_first_platform_was_posted_stays_unknown(desk, monkeypatch):
    _failed(desk)
    posts = publisher.InstagramGraphPublisher.publish

    def then_gone(self, envelope):
        try:
            return posts(self, envelope)
        finally:
            desk.video.unlink()
    monkeypatch.setattr(publisher.InstagramGraphPublisher, "publish", then_gone)
    with pytest.raises(FileNotFoundError):
        desk.co.retry_reel(desk.run_id)
    assert desk.web.posted == ["instagram"] and _retry_row(desk)["status"] == "unknown"


@pytest.fixture
def unknown(desk):
    _failed(desk, ["facebook"])
    desk.web.upload_post = lambda platforms: (502, {"message": "gateway"})
    assert "outcome is not known" in desk.co.retry_reel(desk.run_id)
    return desk


def test_a_retry_of_unknown_outcome_has_its_two_answers_on_its_page(unknown):
    text, buttons = _answers(unknown)
    assert buttons == [f"rpok:{unknown.key}:1", f"rpno:{unknown.key}:1"] and "Look at Facebook" in text
    sent = list(unknown.web.sent)
    assert "two answers" in unknown.co.retry_reel(unknown.run_id) and unknown.web.sent == sent


def test_it_posted_settles_the_run_and_nothing_is_sent_again(unknown):
    said = unknown.handle("rpok", f"{unknown.key}:1")
    assert "posted" in str(said) and unknown.db.get_run(unknown.run_id)["status"] == "published"
    booked = unknown.db.list_scheduled_posts(("published",), run_id=unknown.run_id)
    assert [p["id"] for p in booked] == [unknown.co.reel]
    assert reel_failed_platforms(unknown.db, unknown.run_id) == ([], 1)
    assert "Nothing was changed" in str(unknown.handle("rpno", f"{unknown.key}:1"))    # one use
    assert unknown.db.get_run(unknown.run_id)["status"] == "published"


def test_it_did_not_post_gives_the_retry_back_and_an_older_answer_settles_nothing(unknown):
    assert "did not post" in str(unknown.handle("rpno", f"{unknown.key}:1"))
    assert _answers(unknown)[1] == [f"retryreelask:{unknown.key}"]
    unknown.co.retry_reel(unknown.run_id)                                               # unknown too
    assert "Nothing was changed" in str(unknown.handle("rpok", f"{unknown.key}:1"))
    assert unknown.db.get_run(unknown.run_id)["status"] == "failed"
    assert _answers(unknown)[1] == [f"rpok:{unknown.key}:2", f"rpno:{unknown.key}:2"]
    unknown.handle("rpno", f"{unknown.key}:2")
    assert "retried twice" in unknown.co.retry_reel(unknown.run_id)


def test_there_is_no_answer_while_the_retry_is_under_way(unknown):
    from src.publication_lock import publication_lock
    with publication_lock(unknown.db.db_path, unknown.run_id):
        assert _answers(unknown)[1] == [f"retryreelask:{unknown.key}"]


# ---------------------------------------------------------------- a platform whose answer never came is never offered
def _first_post(desk):
    """The first upload through the real publishers, its outcome on the run as publish_run writes it."""
    status = desk.co.publisher.publish_reel(desk.envelope(desk.run_id))["status"]
    desk.db.update_run(desk.run_id, {"unknown": "publish_unknown"}.get(status, status))
    if status == "unknown":
        desk.db.update_scheduled_post(desk.co.reel, "unknown", detail={"error": "502"})
    return status


def _direct(facebook):
    """The direct publishers' last requests: Instagram takes it, Facebook answers `facebook`."""
    answers = iter([(200, {"id": "ig-1"}), facebook])
    return lambda: next(answers)


def _takes_all(platforms):
    return 200, {"success": True, "results": {p: {"success": True, "post_url": f"https://x/{p}"} for p in platforms}}


def _partly(platforms):
    return 200, {"success": True, "results": {
        "instagram": {"success": True, "post_url": "https://i/1"}, "facebook": {"success": False, "error": "no"}}}


def test_facebook_is_not_offered_while_its_direct_post_is_unanswered(desk):
    """Upload-Post answers 400, Instagram's own API posts, Facebook's finish answers 502."""
    desk.web.finish = _direct((502, {"error": {"message": "gateway"}}))
    assert _first_post(desk) == "unknown"
    assert reel_failed_platforms(desk.db, desk.run_id) == ([], 0) and reel_unsure(desk.db, desk.run_id) == ["facebook"]
    sent = list(desk.web.sent)
    said = desk.co.retry_reel(desk.run_id)
    assert "not known whether Facebook has this Reel" in said and desk.web.sent == sent
    item = next(c for c in notice_conditions.unanswered_uploads(desk.db) if c["run"] == desk.run_id)
    assert "Check Facebook, then" in item["body"]                                       # only what is open is asked
    assert desk.db.settle_upload_answer(desk.run_id, posted=False)["settled"]
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 0)             # Instagram has it
    desk.web.upload_post = _takes_all
    desk.co.retry_reel(desk.run_id)
    assert desk.web.sent[len(sent):] == [("upload-post", "facebook")]
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == reel_unsure(desk.db, desk.run_id) == []


def test_a_partial_first_post_keeps_the_retry_of_the_one_that_refused_whatever_you_answer(desk):
    desk.web.upload_post = _partly
    assert _first_post(desk) == "unknown"
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 0) and reel_unsure(desk.db, desk.run_id) == []
    assert desk.db.settle_upload_answer(desk.run_id, posted=False)["settled"]
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 0)             # Instagram's address is proof


def test_a_platform_named_without_an_address_is_given_back_by_your_answer(desk):
    desk.web.upload_post = lambda platforms: (200, {"success": True, "results": {
        "instagram": {"success": True}, "facebook": {"success": False, "error": "no"}}})
    _first_post(desk)
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == ["facebook"]
    desk.db.settle_upload_answer(desk.run_id, posted=False)
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == ["facebook", "instagram"]


def test_a_retry_of_the_refused_one_leaves_the_open_question_standing(desk):
    """Instagram refused by both, Facebook unanswered: Instagram may go again; the run still asks about Facebook."""
    answers = iter([(400, {"error": {"message": "no"}}), (502, {"error": {"message": "gateway"}})])
    desk.web.finish = lambda: next(answers)
    _first_post(desk)
    assert reel_failed_platforms(desk.db, desk.run_id) == (["instagram"], 0)
    desk.web.upload_post = _takes_all
    said = desk.co.retry_reel(desk.run_id)
    assert desk.web.sent[-1] == ("upload-post", "instagram") and "not known whether Facebook has it" in said
    assert desk.db.get_run(desk.run_id)["status"] == "publish_unknown"
    assert where_unsure(desk.db, desk.run_id) == "Facebook"
    assert "not known whether Facebook" in desk.co.retry_reel(desk.run_id)
    desk.db.settle_upload_answer(desk.run_id, posted=False)
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 1)


def test_an_unknown_direct_post_in_a_retry_is_given_back_only_by_your_answer_to_it(desk):
    _failed(desk, ["facebook"])
    desk.web.finish = lambda: (502, {"error": {"message": "gateway"}})
    assert "outcome is not known" in desk.co.retry_reel(desk.run_id)
    assert reel_failed_platforms(desk.db, desk.run_id) == ([], 1) and reel_unsure(desk.db, desk.run_id) == ["facebook"]
    assert _answers(desk)[1] == [f"rpok:{desk.key}:1", f"rpno:{desk.key}:1"]
    desk.handle("rpno", f"{desk.key}:1")
    assert reel_failed_platforms(desk.db, desk.run_id) == (["facebook"], 1)
    desk.db.record_publication(desk.topic, desk.run_id, "facebook-page", "unknown", {"platforms": ["facebook"]})
    assert reel_failed_platforms(desk.db, desk.run_id) == ([], 1)                       # a later upload is not answered


def test_an_upload_that_raised_after_a_refusal_is_unanswered_everywhere(desk):
    _failed(desk)
    desk.db.record_publication(desk.topic, desk.run_id, "coordinator", "unknown", {"error_type": "RuntimeError"})
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == []
    assert reel_unsure(desk.db, desk.run_id) == ["facebook", "instagram"]


def test_the_video_of_an_unanswered_retry_is_kept(unknown):
    from src.retention import still_postable
    assert unknown.run_id in still_postable(unknown.db)


# -------------------------------------------------------------------------- a connection that broke on the way
@pytest.mark.parametrize("error", [
    requests.ReadTimeout("read timed out"),
    requests.ConnectionError("('Connection aborted.', ConnectionResetError(10054, 'reset by peer'))"),
    requests.ConnectionError("('Connection aborted.', BrokenPipeError(32, 'Broken pipe'))")])
def test_a_connection_that_broke_after_the_request_began_is_asked_about_and_not_sent_again(desk, error):
    def breaks(platforms):
        raise error
    desk.web.upload_post = breaks
    assert _first_post(desk) == "unknown"
    assert desk.web.sent == [("upload-post", "facebook", "instagram")] and desk.web.posted == []
    assert reel_failed_platforms(desk.db, desk.run_id)[0] == []


def test_a_connection_that_was_never_made_goes_to_the_direct_publishers(desk):
    def refuses(platforms):
        raise requests.ConnectionError("Caused by NewConnectionError('Failed to establish a new connection')")
    desk.web.upload_post = refuses
    assert _first_post(desk) == "published" and sorted(desk.web.posted) == ["facebook", "instagram"]


# ----------------------------------------------------------------------------- beside the daily posts and Claude first
def test_what_upload_posts_record_shows_answers_an_open_platform(desk):
    _failed(desk, ["facebook"])
    desk.web.upload_post = lambda platforms: (502, {"message": "gateway"})
    desk.co.retry_reel(desk.run_id)
    assert reel_unsure(desk.db, desk.run_id) == ["facebook"]
    desk.db.set_setting(posting_view.RECORDED + desk.run_id, json.dumps({"facebook": "https://f/1"}))
    assert reel_unsure(desk.db, desk.run_id) == [] and reel_failed_platforms(desk.db, desk.run_id) == ([], 1)


@pytest.mark.parametrize("channel", ["upload-post:fb_text", "upload-post:fb_photo", "upload-post:fb_gallery"])
@pytest.mark.parametrize("status", ["published", "failed", "unknown"])
def test_a_feed_post_is_never_the_reels(desk, channel, status):
    _failed(desk, ["instagram"])
    desk.db.record_publication(desk.topic, desk.run_id, channel, status, {
        "platforms": ["facebook"], "retry": "", "post_urls": {"instagram": "https://i/1"}})
    assert reel_failed_platforms(desk.db, desk.run_id) == (["instagram"], 0) and reel_unsure(desk.db, desk.run_id) == []


def test_nothing_is_sent_again_while_the_second_fact_check_is_missing(desk, monkeypatch):
    from src import second_check
    _failed(desk)
    monkeypatch.setattr(second_check, "needed", lambda payload: True)
    monkeypatch.setattr(second_check, "state", lambda payload, run_dir: second_check.MISSING)
    said = desk.co.retry_reel(desk.run_id)
    assert "second fact check" in said and desk.web.sent == []
    assert not any(p["channel"] == "reel-retry" for p in desk.db.list_publications(desk.run_id))


def test_a_rehearsal_says_that_it_rehearses(desk, monkeypatch, caplog):
    from src import rehearsal
    monkeypatch.setattr(publisher.UploadPostPublisher, "publish", lambda self, envelope: {"post_urls": {
        p: f"https://x/{p}" for p in envelope["platforms"]}})
    with caplog.at_level("INFO", logger="src.publisher"):
        desk.co.publisher.publish_reel(desk.envelope(desk.run_id))
        token = rehearsal._SIDE.set(desk.video.parent)
        try:
            desk.co.publisher.publish_reel(desk.envelope(desk.run_id))
        finally:
            rehearsal._SIDE.reset(token)
    said = [r.getMessage() for r in caplog.records if " via upload-post..." in r.getMessage()]
    assert said == [f"{word} facebook+instagram via upload-post..." for word in ("Publishing", "Rehearsing")]
