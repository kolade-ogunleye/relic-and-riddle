"""Operator ruling 2026-12-19: a YouTube Short whose newest row is "unknown" or "failed" is found or settled, never
re-sent on Upload-Post's word alone. Its order: Upload-Post's own record first (the upload history by request_id, and
the status answer's retried_in), then your check in YouTube Studio ("It's on YouTube" / "Not there, post it"); only
after "Not there": the Retry endpoint for the upload, and when that answers nothing_to_retry (or the upload has no
platform result) ONE fresh upload under a NEW idempotency key. Before, Post Short now was refused for good once a
Short was "unknown", and a re-post reused run_id:youtube-short, so Upload-Post could only hand back the old job.

The HTTP client is faked throughout with the answer shapes of docs.upload-post.com (api/upload-status,
api/upload-history, api/retry-post): no network, nothing is posted."""
import json
from types import SimpleNamespace

import pytest

import main
from src import config, control, notifications, posting_view, publisher
from src.publisher import MetaPublisher, UploadPostPublisher

RUN = "run_fixture_short_2"
FIRST = RUN + ":youtube-short"
SHORT_URL = "https://www.youtube.com/shorts/abcDEF12345"
NO_ANSWER = {"status": "failed", "results": [{"platform": "youtube", "success": False, "message": "no activity"}]}


class Api:
    """Fake requests.get / requests.post for Upload-Post: status and history answers by request_id, the retry's
    answer, and the upload's. Every POST is kept (url, its request_id or Idempotency-Key)."""

    def __init__(self, monkeypatch, history=None, status=None, retry=None, upload_status=None):
        self.history = history or {}
        self.status = status or {}
        self.retry = retry or (409, {"success": False, "error_code": "nothing_to_retry", "error": "nothing failed"})
        self.upload_status = upload_status or {"status": "completed", "results": [
            {"platform": "youtube", "success": True, "post_url": "https://www.youtube.com/shorts/newUPLOAD99"}]}
        self.gets, self.posts, self.keys = [], [], []
        monkeypatch.setattr(publisher.requests, "get", self.get)
        monkeypatch.setattr(publisher.requests, "post", self.post)

    @staticmethod
    def _answer(code, body):
        return SimpleNamespace(status_code=code, json=lambda: body, text=json.dumps(body))

    def get(self, url, headers=None, params=None, timeout=None):
        rid = (params or {}).get("request_id")
        self.gets.append((url.rsplit("/", 1)[-1], rid))
        if url.endswith("/uploadposts/history"):
            return self._answer(200, {"history": self.history.get(rid, []), "in_progress": [], "total": 0, "page": 1,
                                      "limit": 50})
        if rid in self.keys:   # a fresh upload's own key, or a retry's new id
            return self._answer(200, self.upload_status)
        return self._answer(200, self.status.get(rid, NO_ANSWER))

    def post(self, url, headers=None, data=None, files=None, json=None, timeout=None):
        if url.endswith("/uploadposts/posts/retry"):
            self.posts.append(("retry", (json or {}).get("request_id")))
            code, body = self.retry
            if code == 200:
                self.keys.append(body["request_id"])
            return self._answer(code, body)
        key = (headers or {}).get("Idempotency-Key")
        self.posts.append(("upload", key))
        self.keys.append(key)
        return self._answer(200, {"success": True, "request_id": key})


def _uploader():
    return UploadPostPublisher(api_key="k" * 20, user="profile", base_url="https://api.upload-post.com/api",
                               poll_interval=0)


def _coordinator(db, tmp_path, notes=None):
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.publisher = db, MetaPublisher(db=db, publishers=[_uploader()])
    coord._alert = lambda text, **item: (notes if notes is not None else []).append((text, item))
    coord._binding_problem = lambda *a, **k: None
    envelope = {"topic_id": db.get_run(RUN)["topic_id"], "run_id": RUN,
                "media": {"video_path": str(tmp_path / "m.mp4")},
                "metadata": {"title": "Fixture", "caption": "Checked fixture", "hashtags": [],
                             "is_ai_generated": False}}
    coord.publisher.build_envelope = lambda *a, **k: dict(envelope)
    return coord


def _handler(db, coord):
    return control.make_command_handler(db, lambda: None, lambda: "", run_actions={
        "shfind": coord.check_youtube_short, "shlive": coord.youtube_short_live, "shnot": coord.repost_youtube_short,
        "ytshort": coord.post_youtube_short})


@pytest.fixture
def short(db, tmp_path, monkeypatch):
    """A posted Reel whose Short's upload went "unknown" under the first key (the 17 Dec shape), its item open; the
    run approved as far as these screens read it (its proof is the posting tests' subject, not this one's)."""
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    monkeypatch.setattr(posting_view, "_short_hold", lambda db_, run_id: None)
    monkeypatch.setattr(control, "_promotion_binding", lambda db_, run_id: {
        "run": run_id, "decision": "approved", "revision": 1, "card": 1, "fingerprint": "f"})
    topic = db.list_all_topics()[0]["id"]
    (tmp_path / "m.mp4").write_bytes(b"offline fixture")
    db.create_run(RUN, topic)
    db.update_run(RUN, "published", master_video_path=tmp_path / "m.mp4", thumbnail_cover_path=tmp_path / "m.mp4",
                  thumbnail_grid_path=tmp_path / "m.mp4",
                  script_payload={"title": "Fixture", "caption": "Checked fixture", "topic_id": topic})
    db.record_publication(topic, RUN, "upload-post", "published",
                          {"status": "published", "post_urls": {"instagram": "https://i/1", "facebook": "https://f/1"}})
    db.record_publication(topic, RUN, "youtube-shorts", "unknown", {
        "error": "Upload-Post did not finish within 900s (last: retryable)", "request_id": FIRST,
        "last_status": "retryable", "caption": "Checked fixture"})
    notifications.post(db, notifications.NEEDS, f"short:{RUN}", "YouTube Short unconfirmed", "check it", run=RUN)
    return topic


def _shorts(db):
    return [(p["status"], json.loads(p["response_payload_json"])) for p in db.list_publications(RUN)
            if p["channel"] == "youtube-shorts"]


def _buttons(rows):
    return [b for row in rows for b in row]


def _not_there(rows):
    return next(b["callback_data"] for b in _buttons(rows) if b.get("callback_data", "").startswith("shnot:"))


# ------------------------------------------------------------------ (a) Upload-Post's own record first
def test_history_found_records_published_and_uploads_nothing(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, history={FIRST: [
        {"platform": "youtube", "success": True, "post_url": SHORT_URL, "platform_post_id": "abcDEF12345",
         "request_id": FIRST}]})
    coord = _coordinator(db, tmp_path)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "Found on YouTube" in text and SHORT_URL in text
    (_, _), (status, said) = _shorts(db)
    assert status == "published" and said["confirmed_by"] == "history" and said["post_urls"] == {"youtube": SHORT_URL}
    assert said["request_id"] == FIRST and api.posts == []
    assert ("history", FIRST) in api.gets
    assert notifications.open_item(db, f"short:{RUN}") is None   # its unconfirmed item closed
    assert main.PipelineCoordinator.youtube_short_id(db, RUN) == "abcDEF12345"
    assert not any("shnot:" in b.get("callback_data", "") for b in _buttons(rows))


def test_a_history_item_without_a_youtube_link_is_not_taken_as_proof(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, history={FIRST: [{"platform": "youtube", "success": True, "post_url": "https://x.example/1"},
                                            {"platform": "youtube", "success": False, "error_message": "quota"}]})
    text, _ = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "not found" in text and "gives no YouTube link" in text
    assert [s for s, _ in _shorts(db)] == ["unknown"] and api.posts == []


def test_the_status_answers_retried_in_records_published(db, short, monkeypatch, tmp_path):
    status = {"status": "retryable", "results": [{"platform": "youtube", "success": False, "message": "timeout",
                                                  "retried_in": {"request_id": "up-retry-1", "success": True,
                                                                 "post_url": SHORT_URL}}]}
    api = Api(monkeypatch, status={FIRST: status})
    text, _ = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "Found on YouTube" in text
    status_, said = _shorts(db)[-1]
    assert status_ == "published" and said["confirmed_by"] == "status-retried-in"
    assert said["request_id"] == "up-retry-1" and said["retry_of"] == FIRST and api.posts == []


# ------------------------------------------------------------------ (b) not found: Studio and your answer
def test_history_empty_offers_studio_and_the_two_answers(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch)
    text, rows = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert text.startswith("🔎 <b>YouTube Short not found</b>")
    buttons = _buttons(rows)
    studio = next(b for b in buttons if "url" in b)
    assert studio["url"].startswith("https://studio.youtube.com/")
    labels = [b["text"] for b in buttons]
    assert "✅ It's on YouTube" in labels and "📤 Not there, post it" in labels
    assert all(len(label) <= 28 for label in labels) and labels.count("🏠 Dashboard") == 1
    assert f"[Short {db.run_key(RUN)}]" in text   # a reply with the link finds the Short
    assert [s for s, _ in _shorts(db)] == ["unknown"] and api.posts == []


def test_the_posting_page_offers_the_check_never_post_short_now(db, short, monkeypatch, tmp_path):
    text, rows = posting_view.posting_episode(db, RUN)
    data = [b.get("callback_data", "") for b in _buttons(rows)]
    assert f"shfind:{db.run_key(RUN)}" in data and not any(d.startswith("ytshort") for d in data)
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    assert all(k in SCREENS and SCREENS[k][2] == "cposts:" and k in NOT_REPLAYABLE
               for k in ("shfind", "shlive", "shnot"))


def test_a_failed_short_is_checked_first_too(db, short, monkeypatch, tmp_path):
    """A failed row (Upload-Post's "failed": no activity for an hour) is looked up first as well; Post Short now is
    not offered for it."""
    db.record_publication(short, RUN, "youtube-shorts", "failed", {
        "error": "no successful platform", "request_id": FIRST, "confirmed_by": "status-recheck"})
    with db._conn() as conn:   # as a first upload that failed outright records it (no unknown row before it)
        conn.execute("DELETE FROM publications WHERE run_id = ? AND channel = 'youtube-shorts' AND status = 'unknown'",
                     (RUN,))
    _, rows = posting_view.posting_episode(db, RUN)
    data = [b.get("callback_data", "") for b in _buttons(rows)]
    assert f"shfind:{db.run_key(RUN)}" in data and f"ytshortask:{db.run_key(RUN)}" not in data
    assert posting_view.short_refusal(db, RUN) == posting_view.SHORT_SENT_BEFORE
    Api(monkeypatch)
    assert posting_view.SHORT_SENT_BEFORE in _coordinator(db, tmp_path).post_youtube_short(RUN)


# ------------------------------------------------------------------ It's on YouTube
@pytest.mark.parametrize("link", [None, SHORT_URL, "https://youtu.be/abcDEF12345"])
def test_its_on_youtube_records_published(db, short, monkeypatch, tmp_path, link):
    api = Api(monkeypatch)
    handler = _handler(db, _coordinator(db, tmp_path))
    text, _ = handler("shlive", db.run_key(RUN) + (f" {link}" if link else ""))
    assert "Recorded: the YouTube Short is on YouTube" in text
    status, said = _shorts(db)[-1]
    assert status == "published" and said["confirmed_by"] == "operator"
    assert said["post_urls"] == ({"youtube": link} if link else {}) and said["request_id"] == FIRST
    assert notifications.open_item(db, f"short:{RUN}") is None and api.posts == []
    again, _ = handler("shlive", db.run_key(RUN))   # once only
    assert "already settled" in again and len(_shorts(db)) == 2


@pytest.mark.parametrize("link", ["https://youtube.com.example.org/shorts/abcDEF12345", "javascript:alert(1)",
                                  "https://example.org/watch?v=abcDEF12345", "not a link"])
def test_a_non_youtube_link_is_refused_and_nothing_is_recorded(db, short, monkeypatch, tmp_path, link):
    api = Api(monkeypatch)
    text, _ = _handler(db, _coordinator(db, tmp_path))("shlive", f"{db.run_key(RUN)} {link}")
    assert "Nothing was recorded" in text and "not a YouTube link" in text
    assert [s for s, _ in _shorts(db)] == ["unknown"] and api.posts == []


def test_a_reply_to_the_check_screen_carries_the_link(db, short, monkeypatch):
    """The bot turns a reply to the check screen into shlive with the first link in it (never /ask, the reply
    fallback, which would spend on a question)."""
    from src.telegram_bot import TelegramApprovalBot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    seen = []
    marker = posting_view.SHORT_REPLY_MARK.format(key=db.run_key(RUN))

    def fake_api(method, data=None, **kw):
        if method == "getUpdates":
            return [{"update_id": 100, "message": {
                "message_id": 888, "from": {"id": 555, "username": "admin"}, "chat": {"id": 555},
                "text": f"here it is {SHORT_URL}",
                "reply_to_message": {"message_id": 777, "text": f"🔎 YouTube Short not found\n\n{marker}"}}}]
        return {"message_id": 999} if method == "sendMessage" else {}
    monkeypatch.setattr(bot, "_api", fake_api)
    bot.poll_once(lambda command, args: seen.append((command, args)) or "ok")
    bot.drain()
    assert seen == [("shlive", f"{db.run_key(RUN)} {SHORT_URL}")]


# ------------------------------------------------------------------ (c) only after "Not there"
def test_not_there_calls_the_retry_for_the_original_request(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, retry=(200, {"success": True, "message": "Retry scheduled", "request_id": "up-retry-7",
                                        "job_id": "job-7"}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    text, _ = handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST)]   # the retry, never a second upload
    assert "posted by Upload-Post's retry" in text
    rows_ = _shorts(db)
    assert [s for s, _ in rows_] == ["unknown", "unknown", "published"]
    assert rows_[1][1]["request_id"] == "up-retry-7" and rows_[1][1]["retry_of"] == FIRST   # recorded before the wait
    assert rows_[2][1]["request_id"] == "up-retry-7"
    assert notifications.open_item(db, f"short:{RUN}") is None


@pytest.mark.parametrize("retry", [
    (409, {"success": False, "error_code": "nothing_to_retry", "error": "No failed platforms", "published_in": {}}),
    (404, {"success": False, "error_code": "retry_media_expired", "error": "media expired"})])
def test_nothing_to_retry_makes_one_fresh_upload_under_a_new_key(db, short, monkeypatch, tmp_path, retry):
    api = Api(monkeypatch, retry=retry)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    text, _ = handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST), ("upload", FIRST + ":2")]   # ONE upload, a NEW Idempotency-Key
    assert "posted by a new upload" in text
    status, said = _shorts(db)[-1]
    assert status == "published" and said["request_id"] == FIRST + ":2"
    from src import audience   # its metrics are asked by the key it went up under
    assert audience.targets({"run_id": RUN, "channel": "youtube-shorts", "response": said}, {}) == [
        ("youtube", FIRST + ":2", "youtube")]


def test_an_upload_with_no_platform_result_skips_the_retry_and_each_attempt_takes_its_own_key(
        db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, status={FIRST: {"status": "failed", "results": []}},
              upload_status={"status": "failed", "results": [{"platform": "youtube", "success": False,
                                                              "error": "processing abandoned"}]})
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("upload", FIRST + ":2")]
    _, rows = handler("shfind", db.run_key(RUN))   # the second attempt's request is looked up too
    assert ("history", FIRST + ":2") in api.gets
    api.status[FIRST + ":2"] = {"status": "failed", "results": []}
    api.keys.remove(FIRST + ":2")
    handler(*_not_there(rows).split(":", 1))
    assert api.posts[-1] == ("upload", FIRST + ":3")


def test_nothing_to_retry_naming_a_published_retry_uploads_nothing(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, retry=(409, {"success": False, "error_code": "nothing_to_retry", "error": "done",
                                        "published_in": {"youtube": "up-retry-3"}}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    text, _ = handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST)] and "unconfirmed" in text
    status, said = _shorts(db)[-1]
    assert status == "unknown" and said["request_id"] == "up-retry-3"   # the re-check and the lookup ask it now


# ------------------------------------------------------------------ (d) never without your "Not there"
def test_no_path_re_posts_without_your_not_there(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, status={FIRST: {"status": "retryable", "results": [
        {"platform": "youtube", "success": False, "message": "upload stalled"}]}},
              retry=(200, {"success": True, "request_id": "up-retry-9"}))
    coord = _coordinator(db, tmp_path)
    handler = _handler(db, coord)
    key = db.run_key(RUN)
    for _ in range(3):
        coord.recheck_shorts()                         # the stability re-check: status reads only
    handler("shfind", key)                             # the lookup
    handler("shlive", f"{key} https://example.org/x")  # a refused link
    handler("ytshortask", key)                         # Post Short now
    handler("ytshort", f"{key}:forged")
    assert "outcome is unknown" in coord.post_youtube_short(RUN)
    handler("shnot", key)                              # no confirmation
    handler("shnot", f"{key}:forged")                  # a forged one
    assert api.posts == []
    _, rows = handler("shfind", key)
    yes = _not_there(rows)
    db.record_publication(short, RUN, "youtube-shorts", "unknown", {"request_id": FIRST, "error": "x"})
    stale, _ = handler(*yes.split(":", 1))             # the Short changed since the screen: stale
    assert "Nothing was sent" in stale and api.posts == []
    _, rows = handler("shfind", key)
    yes = _not_there(rows)
    handler(*yes.split(":", 1))
    handler(*yes.split(":", 1))                        # used once
    assert api.posts == [("retry", FIRST)]


def test_the_check_screen_offers_no_repost_while_upload_post_still_uploads(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, status={FIRST: {"status": "processing", "results": []}})
    text, rows = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "still uploading" in text and not any("shnot:" in b.get("callback_data", "") for b in _buttons(rows))
    assert api.posts == []
