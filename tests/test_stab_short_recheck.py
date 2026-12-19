"""Stability row D: a YouTube Short whose upload confirmation timed out stayed "unknown" for good (17 Dec 2026: the
Short was live, the poll had given up on "retryable" after 900 s, nothing asked again). The request id is kept, and a
read-only re-check (the status endpoint only, never an upload) settles the Short when Upload-Post answers. The HTTP
client is faked throughout: no network."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

import main
from src import notifications, publisher
from src.publisher import MetaPublisher, UploadPostPublisher

RUN = "run_fixture_short_1"
SHORT_URL = "https://www.youtube.com/shorts/abcDEF12345"


class Http:
    """Fake requests.get / requests.post: GETs answer from `answers` (the last one repeats); every POST is counted."""

    def __init__(self, monkeypatch, *answers, post_body=None):
        self.answers, self.gets, self.posts, self.post_body = list(answers), [], [], post_body
        monkeypatch.setattr(publisher.requests, "get", self.get)
        monkeypatch.setattr(publisher.requests, "post", self.post)

    def get(self, url, headers=None, params=None, timeout=None):
        self.gets.append((url, dict(params or {})))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(status_code=200, json=lambda: answer, text=json.dumps(answer))

    def post(self, url, **kw):
        self.posts.append(url)
        if self.post_body is None:
            raise AssertionError(f"an upload was sent: {url}")
        return SimpleNamespace(status_code=200, json=lambda: self.post_body, text="")


def _uploader(**kw):
    return UploadPostPublisher(api_key="k" * 20, user="profile", base_url="https://api.upload-post.com/api",
                               poll_interval=0, **kw)


def _coordinator(db, notes):
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.publisher = db, MetaPublisher(db=db, publishers=[_uploader()])
    coord._alert = lambda text, **item: notes.append((text, item))
    return coord


def _run_with_unknown_short(db, tmp_path, payload=None, at=None):
    """A posted Reel whose Short is of unknown outcome, recorded as today's code records it ({"error": ...} only),
    with its open "YouTube Short unconfirmed" item and its receipt in Needs you."""
    topic = db.list_all_topics()[0]["id"]
    (tmp_path / "master.mp4").write_bytes(b"offline fixture")
    db.create_run(RUN, topic)
    db.update_run(RUN, "published", master_video_path=tmp_path / "master.mp4",
                  script_payload={"title": "Fixture", "caption": "Checked fixture", "topic_id": topic})
    db.record_publication(topic, RUN, "upload-post", "published",
                          {"status": "published", "post_urls": {"instagram": "https://i/1", "facebook": "https://f/1"}})
    db.record_publication(topic, RUN, "youtube-shorts", "unknown",
                          payload or {"error": "Upload-Post did not finish within 900s (last: retryable)"})
    if at is not None:
        with db._conn() as conn:
            conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ? AND channel = 'youtube-shorts'",
                         (at.isoformat(), RUN))
    notifications.post(db, notifications.NEEDS, f"short:{RUN}", "YouTube Short unconfirmed", "check it", run=RUN)
    notifications.post(db, notifications.NEEDS, f"posted:{RUN}", "Posted, partly unconfirmed", "Short unconfirmed",
                       run=RUN, replace=True)
    return topic


def _shorts(db):
    return [(p["status"], json.loads(p["response_payload_json"])) for p in db.list_publications(RUN)
            if p["channel"] == "youtube-shorts"]


# ------------------------------------------------------------------ (a) the request id is kept
@pytest.mark.parametrize("answer_id, kept", [(None, RUN + ":youtube-short"), ("up-7f3", "up-7f3")])
def test_a_short_whose_poll_times_out_records_its_request_id(db, monkeypatch, tmp_path, answer_id, kept):
    video = tmp_path / "master.mp4"
    video.write_bytes(b"offline fixture")
    topic = db.list_all_topics()[0]["id"]
    db.create_run(RUN, topic)
    http = Http(monkeypatch, {"status": "retryable", "completed": 0, "total": 1},
                post_body={"success": True, **({"request_id": answer_id} if answer_id else {})})
    service = MetaPublisher(db=db, publishers=[_uploader(poll_timeout=0.05)])
    out = service.publish_short({"topic_id": topic, "run_id": RUN, "media": {"video_path": str(video)},
                                 "metadata": {"title": "Fixture", "caption": "Checked fixture", "hashtags": [],
                                              "is_ai_generated": False}})
    assert out["status"] == "unknown" and len(http.posts) == 1
    assert {p["request_id"] for _, p in http.gets} == {kept}   # it polled that key
    (status, said), = _shorts(db)
    assert status == "unknown" and said["request_id"] == kept and said["last_status"] == "retryable"
    assert said["caption"]   # what the Short said, for the ledger once it is confirmed


# ------------------------------------------------------------------ (b) completed: published, item closed
def test_a_later_completed_answer_publishes_the_short_and_closes_its_item(db, monkeypatch, tmp_path):
    monkeypatch.setattr("main.PipelineCoordinator.only_promoted", False, raising=False)   # a live service (r3 L-a)
    _run_with_unknown_short(db, tmp_path)
    done = {"status": "completed", "results": [{"platform": "youtube", "success": True, "post_url": SHORT_URL}]}
    http = Http(monkeypatch, *[{"status": "retryable", "completed": 0, "total": 1}] * 3, done)
    notes = []
    coord = _coordinator(db, notes)
    for n in range(3):
        assert coord.recheck_shorts() == {RUN: "unknown"}
        assert len(http.gets) == n + 1 and [s for s, _ in _shorts(db)] == ["unknown"]
        assert notifications.open_item(db, f"short:{RUN}") is not None
    assert coord.recheck_shorts() == {RUN: "published"}
    rows = _shorts(db)
    assert [s for s, _ in rows] == ["unknown", "published"]   # exactly 1 new row, the old one kept as it was
    assert rows[1][1]["post_urls"]["youtube"] == SHORT_URL and rows[1][1]["confirmed_by"] == "status-recheck"
    assert rows[1][1]["request_id"] == RUN + ":youtube-short"
    # a row shaped like the 17 Dec one ({"error": ...} only) is asked by the key every Short upload sends
    assert {p["request_id"] for _, p in http.gets} == {RUN + ":youtube-short"}
    assert all(url.endswith("/uploadposts/status") for url, _ in http.gets)
    assert notifications.open_item(db, f"short:{RUN}") is None
    receipt = notifications.open_item(db, f"posted:{RUN}")
    assert receipt["section"] == notifications.INFO   # the receipt left Needs you
    assert any("YouTube Short confirmed" in text and SHORT_URL in text for text, _ in notes)
    assert main.PipelineCoordinator.youtube_short_id(db, RUN) == "abcDEF12345"
    # two more passes: nothing asked, nothing written
    asked, written = len(http.gets), len(db.list_publications(RUN))
    assert coord.recheck_shorts() == {} and coord.recheck_shorts() == {}
    assert len(http.gets) == asked and len(db.list_publications(RUN)) == written
    assert "already posted" in coord.post_youtube_short(RUN)
    assert http.posts == []   # (e) no upload on any re-check path


# ------------------------------------------------------------------ (c) failed: failed with the reason
def test_a_failed_answer_records_the_reason_and_the_short_is_still_refused(db, monkeypatch, tmp_path):
    monkeypatch.setattr("main.PipelineCoordinator.only_promoted", False, raising=False)   # a live service (r3 L-a)
    _run_with_unknown_short(db, tmp_path)
    failed = {"status": "failed", "results": [{"platform": "youtube", "success": False,
                                               "error": "The user has exceeded the number of videos they may upload"}]}
    http = Http(monkeypatch, failed)
    notes = []
    coord = _coordinator(db, notes)
    assert coord.recheck_shorts() == {RUN: "failed"}
    rows = _shorts(db)
    assert [s for s, _ in rows] == ["unknown", "failed"]
    assert "exceeded the number of videos" in rows[1][1]["error"] and rows[1][1]["confirmed_by"] == "status-recheck"
    item = notifications.open_item(db, f"short:{RUN}")
    assert item and item["section"] == notifications.NEEDS
    assert any("YouTube Short failed" in text and "exceeded the number of videos" in text for text, _ in notes)
    assert coord.recheck_shorts() == {} and len(http.gets) == 1   # settled: not asked again
    assert "outcome is unknown" in coord.post_youtube_short(RUN)   # the duplicate guard is unchanged
    assert http.posts == []


# ------------------------------------------------------------------ (d) no answer: unchanged, bounded, said once
@pytest.mark.parametrize("answer", [{"status": "retryable"}, requests.ConnectionError("no route"),
                                    {"success": False, "message": "not found"}])
def test_an_unanswered_short_is_asked_a_bounded_number_of_times_then_said_once(db, monkeypatch, tmp_path, answer):
    monkeypatch.setattr(main, "SHORT_RECHECK_TRIES", 3)
    _run_with_unknown_short(db, tmp_path)
    http = Http(monkeypatch, answer)
    notes = []
    coord = _coordinator(db, notes)
    for _ in range(5):
        coord.recheck_shorts()
    assert len(http.gets) == 3 and [s for s, _ in _shorts(db)] == ["unknown"]
    gave_up = [text for text, item in notes if "still unconfirmed" in text]
    assert len(gave_up) == 1 and "3 checks" in gave_up[0] and "YouTube Studio" in gave_up[0]
    assert notifications.open_item(db, f"short:{RUN}")["section"] == notifications.NEEDS
    assert http.posts == []


def test_a_short_older_than_the_window_is_not_asked(db, monkeypatch, tmp_path):
    _run_with_unknown_short(db, tmp_path, at=datetime.now(UTC) - timedelta(hours=main.SHORT_RECHECK_HOURS + 1))
    http = Http(monkeypatch, {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                                  "post_url": SHORT_URL}]})
    notes = []
    assert _coordinator(db, notes).recheck_shorts() == {}
    assert http.gets == [] and http.posts == [] and notes == []
    assert notifications.open_item(db, f"short:{RUN}") is not None


def test_a_stored_request_id_is_the_one_asked(db, monkeypatch, tmp_path):
    _run_with_unknown_short(db, tmp_path, payload={"error": "x", "request_id": "up-7f3", "last_status": "retryable"})
    http = Http(monkeypatch, {"status": "retryable"})
    _coordinator(db, []).recheck_shorts()
    assert [p["request_id"] for _, p in http.gets] == ["up-7f3"] and http.posts == []


def test_without_upload_post_nothing_is_asked(db, monkeypatch, tmp_path):
    _run_with_unknown_short(db, tmp_path)
    monkeypatch.setattr(main, "SHORT_RECHECK_TRIES", 2)
    http = Http(monkeypatch, {"status": "completed"})
    notes = []
    coord = _coordinator(db, notes)
    coord.publisher = MetaPublisher(db=db, publishers=[UploadPostPublisher(api_key="", user="")])
    for _ in range(3):
        coord.recheck_shorts()
    assert http.gets == [] and http.posts == [] and [s for s, _ in _shorts(db)] == ["unknown"]
    assert notes == []   # nothing was asked, so no "stopped asking" either


def test_a_read_that_raises_is_counted_and_the_limit_holds(db, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SHORT_RECHECK_TRIES", 3)
    _run_with_unknown_short(db, tmp_path)
    Http(monkeypatch, {"status": "retryable"})
    notes, calls = [], []
    coord = _coordinator(db, notes)

    def boom(run_id):
        calls.append(run_id)
        raise RuntimeError("boom")
    monkeypatch.setattr(coord.publisher, "recheck_short", boom)
    for _ in range(5):
        assert coord.recheck_shorts() in ({RUN: "unknown"}, {})   # logged, never raised
    assert len(calls) == 3 and len([t for t, _ in notes if "still unconfirmed" in t]) == 1


# ------------------------------------------------------------------ review follow-ups (lander, 409726b9)
@pytest.mark.parametrize("results", [[{"success": True, "post_url": SHORT_URL}],   # no platform: KeyError
                                     ["youtube", "ok"]])                            # not records: AttributeError
def test_a_malformed_completed_answer_is_no_answer_and_the_limit_holds(db, monkeypatch, tmp_path, results):
    monkeypatch.setattr(main, "SHORT_RECHECK_TRIES", 3)
    _run_with_unknown_short(db, tmp_path)
    http = Http(monkeypatch, {"status": "completed", "results": results})
    notes = []
    coord = _coordinator(db, notes)
    for _ in range(5):
        coord.recheck_shorts()
    assert len(http.gets) == 3 and [s for s, _ in _shorts(db)] == ["unknown"] and http.posts == []
    assert len([t for t, _ in notes if "still unconfirmed" in t]) == 1


def test_a_voice_note_fault_after_the_row_still_settles_the_notices(db, monkeypatch, tmp_path):
    _run_with_unknown_short(db, tmp_path)
    Http(monkeypatch, {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                           "post_url": SHORT_URL}]})
    notes = []
    coord = _coordinator(db, notes)
    monkeypatch.setattr(coord.publisher, "voice_posted_confirmed",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit down")))
    assert coord.recheck_shorts() == {RUN: "published"}
    assert [s for s, _ in _shorts(db)] == ["unknown", "published"]
    assert notifications.open_item(db, f"short:{RUN}") is None
    assert notifications.open_item(db, f"posted:{RUN}")["section"] == notifications.INFO
    assert any("YouTube Short confirmed" in t for t, _ in notes)


def test_notices_left_open_by_a_fault_after_the_row_are_settled_on_a_later_pass(db, monkeypatch, tmp_path):
    _run_with_unknown_short(db, tmp_path)
    http = Http(monkeypatch, {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                                  "post_url": SHORT_URL}]})
    coord = _coordinator(db, [])
    with monkeypatch.context() as m:
        m.setattr(coord, "_short_confirmed", lambda *a: (_ for _ in ()).throw(RuntimeError("panel down")))
        m.setattr(coord.publisher, "rechecked_shorts", lambda: [])   # the same pass's sweep is out too
        coord.recheck_shorts()
    assert [s for s, _ in _shorts(db)] == ["unknown", "published"]
    assert notifications.open_item(db, f"short:{RUN}") is not None   # left open by the fault
    coord.recheck_shorts()
    assert len(http.gets) == 1 and http.posts == []   # settled from the row: not asked again
    assert notifications.open_item(db, f"short:{RUN}") is None
    assert notifications.open_item(db, f"posted:{RUN}")["section"] == notifications.INFO


@pytest.mark.parametrize("url, kept", [
    (SHORT_URL, True), ("https://youtu.be/abcDEF12345", True), ("https://m.youtube.com/shorts/abcDEF12345", True),
    ("https://youtube.com.example.org/shorts/abcDEF12345", False), ("https://example.org/watch?v=abcDEF12345", False),
    ("javascript:alert(1)", False), (None, False)])
def test_only_a_youtube_link_is_kept_and_a_missing_one_is_said(db, monkeypatch, tmp_path, url, kept):
    _run_with_unknown_short(db, tmp_path)
    Http(monkeypatch, {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                           **({"post_url": url} if url else {})}]})
    notes = []
    assert _coordinator(db, notes).recheck_shorts() == {RUN: "published"}
    (_, row), = [r for r in _shorts(db) if r[0] == "published"]
    said = next(t for t, _ in notes if "YouTube Short confirmed" in t)
    if kept:
        assert row["post_urls"] == {"youtube": url} and "link_note" not in row and url in said
    else:
        assert row["post_urls"] == {} and (not url or url not in said)
        assert row["link_note"] == ("Upload-Post gave a link that is not a YouTube address; it was not kept" if url
                                    else "Upload-Post gave no link")
        assert row["link_note"] in said and "YouTube Studio" in said


def test_an_isolated_recovery_copy_asks_nothing_and_counts_nothing(db, monkeypatch, tmp_path):
    from src import config
    monkeypatch.setattr(main, "SHORT_RECHECK_TRIES", 2)
    _run_with_unknown_short(db, tmp_path)
    (tmp_path / ".restore-isolated").write_text("x")
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    http = Http(monkeypatch, {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                                  "post_url": SHORT_URL}]})
    notes = []
    coord = _coordinator(db, notes)
    for _ in range(4):
        coord.recheck_shorts()
    row_id = next(p["id"] for p in db.list_publications(RUN) if p["channel"] == "youtube-shorts")
    assert http.gets == [] and http.posts == [] and notes == [] and [s for s, _ in _shorts(db)] == ["unknown"]
    assert json.loads(db.get_setting(f"{main.SHORT_RECHECK_PREFIX}{row_id}") or "{}").get("tries", 0) == 0
