"""Operator ruling 2026-12-19: a YouTube Short whose newest row is "unknown" or "failed" is found or settled, never
re-sent on Upload-Post's word alone. Its order: Upload-Post's own record first (the upload history by request_id, and
the status answer's retried_in), then your check in YouTube Studio ("It's on YouTube" / "Not there, post it"); only
after "Not there": the Retry endpoint for the ORIGINAL upload, and only when Upload-Post holds no platform result for
it, or the retry answers a documented 404, ONE fresh upload under a NEW idempotency key. Before, Post Short now was
refused for good once a Short was "unknown", and a re-post reused run_id:youtube-short, so Upload-Post could only hand
back the old job.

Review round 1: nothing_to_retry is never a reason to upload, and records nothing (H1); Upload-Post saying YouTube
took it without a link ("probably posted") or a retry still in flight withholds "Not there" (H1, M3); one Short
action per run at a time, a row before each POST, a newer confirmation revokes the older (M2); "It's on YouTube" has
an Undo (M1); a dry-run service refuses every Short action before any call (L6); published bookkeeping is once only
(L7); lookups use short timeouts (L8); a history item of another request is no evidence (L5).

The HTTP client is faked throughout with the answer shapes of docs.upload-post.com (api/upload-status,
api/upload-history, api/retry-post): no network, nothing is posted."""
import json
from pathlib import Path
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
        self.gets, self.posts, self.keys, self.timeouts = [], [], [], []
        self.post_delay = 0.0
        self.upload_answer = None   # (code, body) for the upload POST, else its documented success
        monkeypatch.setattr(publisher.requests, "get", self.get)
        monkeypatch.setattr(publisher.requests, "post", self.post)

    @staticmethod
    def _answer(code, body):
        return SimpleNamespace(status_code=code, json=lambda: body, text=json.dumps(body))

    def get(self, url, headers=None, params=None, timeout=None):
        rid = (params or {}).get("request_id")
        self.gets.append((url.rsplit("/", 1)[-1], rid))
        self.timeouts.append((url.rsplit("/", 1)[-1], rid, timeout))
        if url.endswith("/uploadposts/history"):
            return self._answer(200, {"history": self.history.get(rid, []), "in_progress": [], "total": 0, "page": 1,
                                      "limit": 50})
        if rid in self.keys:   # a fresh upload's own key, or a retry's new id
            return self._answer(200, self.upload_status)
        return self._answer(200, self.status.get(rid, NO_ANSWER))

    def post(self, url, headers=None, data=None, files=None, json=None, timeout=None):
        if self.post_delay:
            import time
            time.sleep(self.post_delay)
        if url.endswith("/uploadposts/posts/retry"):
            self.posts.append(("retry", (json or {}).get("request_id")))
            code, body = self.retry
            if code == 200:
                self.keys.append(body["request_id"])
            return self._answer(code, body)
        key = (headers or {}).get("Idempotency-Key")
        self.posts.append(("upload", key))
        if self.upload_answer:
            return self._answer(*self.upload_answer)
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
        "shundo": coord.undo_youtube_short, "ytshort": coord.post_youtube_short})


@pytest.fixture
def short(db, tmp_path, monkeypatch):
    """A posted Reel whose Short's upload went "unknown" under the first key (the 17 Dec shape), its item open; the
    run approved as far as these screens read it (its proof is the posting tests' subject, not this one's)."""
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    monkeypatch.setattr(config, "BOT_RUNS_DRY", False, raising=False)   # a live service (production's mode)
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


def _offered(rows):
    return [b["text"] for b in _buttons(rows)]


PROBABLY = ["▶️ Open YouTube Studio", "✅ It's on YouTube", "🔎 Check again", "← Episode", "🏠 Dashboard"]


def test_a_history_item_without_a_youtube_link_is_not_taken_as_proof(db, short, monkeypatch, tmp_path):
    """Nor as absence (H1): YouTube took it as far as Upload-Post knows, so "Not there" is withheld."""
    api = Api(monkeypatch, history={FIRST: [
        {"platform": "youtube", "success": True, "post_url": "https://x.example/1", "request_id": FIRST},
        {"platform": "youtube", "success": False, "error_message": "quota", "request_id": FIRST}]})
    text, rows = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "probably posted" in text and "gives no YouTube link" in text
    assert _offered(rows) == PROBABLY and f"[Short {db.run_key(RUN)}]" in text
    assert [s for s, _ in _shorts(db)] == ["unknown"] and api.posts == []


@pytest.mark.parametrize("status", [
    {"status": "completed", "results": [{"platform": "YouTube", "success": True}]},
    {"status": "retryable", "results": [{"platform": "youtube", "success": False,
                                         "retried_in": {"request_id": "up-retry-4", "success": True}}]}])
def test_upload_post_saying_youtube_took_it_without_a_link_withholds_not_there(db, short, monkeypatch, tmp_path,
                                                                               status):
    api = Api(monkeypatch, status={FIRST: status})
    coord = _coordinator(db, tmp_path)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "probably posted" in text and "no YouTube link" in text and _offered(rows) == PROBABLY
    said = coord.repost_youtube_short(RUN)   # even reached without the button: nothing is sent
    assert "Nothing was sent" in said and api.posts == [] and [s for s, _ in _shorts(db)] == ["unknown"]


def test_a_history_item_of_another_request_is_no_evidence(db, short, monkeypatch, tmp_path):
    """L5: Upload-Post's history is asked by request_id; an item naming another request is neither proof nor doubt."""
    Api(monkeypatch, history={FIRST: [{"platform": "youtube", "success": True, "post_url": SHORT_URL,
                                       "request_id": "someone-elses-upload"}]})
    text, rows = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "YouTube Short not found" in text and "📤 Not there, post it" in _offered(rows)
    assert [s for s, _ in _shorts(db)] == ["unknown"]


@pytest.mark.parametrize("retry_status, in_flight", [
    ({"status": "processing", "results": []}, True), ({"status": "not_found"}, True), (None, True),
    ({"status": "failed", "results": [{"platform": "youtube", "success": False, "error": "quota"}]}, False)])
def test_a_retry_that_has_not_succeeded_yet_is_in_flight(db, short, monkeypatch, tmp_path, retry_status, in_flight):
    """M3: a retried_in that is not (yet) a success is asked in its own right; until its own status is final it is in
    flight, and only Check again is offered. A retry whose own status says it failed is over (Not there is offered)."""
    status = {"status": "retryable", "results": [{"platform": "youtube", "success": False,
                                                  "retried_in": {"request_id": "up-retry-5", "success": False}}]}
    api = Api(monkeypatch, status={FIRST: status, **({"up-retry-5": retry_status} if retry_status else {})})
    if retry_status is None:   # its status cannot be read
        get = api.get

        def unreadable(url, **k):
            if (k.get("params") or {}).get("request_id") == "up-retry-5" and url.endswith("/status"):
                raise publisher.requests.ConnectionError("down")
            return get(url, **k)
        monkeypatch.setattr(publisher.requests, "get", unreadable)
    coord = _coordinator(db, tmp_path)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert ("status", "up-retry-5") in api.gets or retry_status is None
    if in_flight:
        assert "still uploading or retrying" in text and _offered(rows) == ["🔎 Check again", "← Episode",
                                                                            "🏠 Dashboard"]
        assert "Nothing was sent" in coord.repost_youtube_short(RUN) and api.posts == []
    else:
        assert "📤 Not there, post it" in _offered(rows)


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
    assert [s for s, _ in rows_] == ["unknown", "unknown", "published"]   # the row before the POST was replaced
    assert rows_[1][1]["request_id"] == "up-retry-7" and rows_[1][1]["retry_of"] == FIRST   # recorded before the wait
    assert rows_[2][1]["request_id"] == "up-retry-7"
    assert notifications.open_item(db, f"short:{RUN}") is None
    lookups = {t for name, rid, t in api.timeouts if rid == FIRST}   # the retry's own wait is the upload's poll
    assert lookups == {publisher.LOOKUP_TIMEOUT}   # L8: every lookup before an answer is short


def test_the_retry_is_always_for_the_original_request(db, short, monkeypatch, tmp_path):
    """M3: after a retry that failed, Not there retries the original upload again, never the retry's own id."""
    db.record_publication(short, RUN, "youtube-shorts", "failed",
                          {"error": "quota", "request_id": "up-retry-2", "retry_of": FIRST})
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-8"}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST)]


def test_a_row_is_written_before_each_post(db, short, monkeypatch, tmp_path):
    """M2: while the POST is out, the Short has a row naming the request it is for; a process that ends there leaves
    it for the next check. Seen from inside the fake POST."""
    seen = []
    for retry, kind in (((200, {"success": True, "request_id": "up-retry-6"}), "retry"),
                        ((404, {"success": False, "error_code": "retry_media_expired"}), "upload")):
        api = Api(monkeypatch, retry=retry)
        def watching(url, post=api.post, **k):
            seen.append(_shorts(db)[-1])
            return post(url, **k)
        monkeypatch.setattr(publisher.requests, "post", watching)
        handler = _handler(db, _coordinator(db, tmp_path))
        _, rows = handler("shfind", db.run_key(RUN))
        handler(*_not_there(rows).split(":", 1))
        if kind == "retry":
            assert seen[-1] == ("unknown", {"error": "retry being sent", "request_id": FIRST,
                                            "last_status": "retry being sent", "caption": "Checked fixture",
                                            **publisher.short_sender()})   # its sender named (review round 5)
            with db._conn() as conn:   # back to the unknown Short for the second round
                conn.execute("DELETE FROM publications WHERE channel = 'youtube-shorts' AND id > "
                             "(SELECT MIN(id) FROM publications WHERE channel = 'youtube-shorts')")
                conn.execute("DELETE FROM content_ledger")
    assert seen[-1][0] == "unknown" and seen[-1][1]["request_id"] == FIRST + ":2"
    assert seen[-1][1]["last_status"] == "upload being sent"


@pytest.mark.parametrize("retry", [
    (409, {"success": False, "error_code": "nothing_to_retry", "error": "No failed platforms", "published_in": {}}),
    (409, {"success": False, "error_code": "nothing_to_retry", "error": "done",
           "published_in": {"YouTube": "up-retry-3"}}),
    (409, {"success": False, "error_code": "job_not_finished", "error": "not run yet"}),
    (404, {"detail": "Not Found"}),                         # a gateway's 404: says nothing about the upload
    (404, {"success": False, "error_code": "retry_unavailable", "error": "gone"})])
def test_nothing_to_retry_never_uploads_and_records_nothing(db, short, monkeypatch, tmp_path, retry):
    """Review round 1 (H1), rewriting the test that asserted the old behaviour (a 409 nothing_to_retry made a fresh
    upload under a new key): a 409 means Upload-Post holds a result for it, so look again. Nothing is uploaded or
    recorded, and the answer shows Upload-Post's words. Nor does a 409 job_not_finished or an undocumented 404 (M3)."""
    api = Api(monkeypatch, retry=retry)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    text, _ = handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST)]                  # the retry only: never an upload
    assert "Nothing was sent" in text and "Look in YouTube Studio again" in text
    if retry[1].get("published_in"):
        assert "a retry, up-retry-3, published YouTube" in text   # its platform key compared case-insensitively
    assert [s for s, _ in _shorts(db)] == ["unknown"]       # nothing recorded


@pytest.mark.parametrize("retry", [
    (404, {"success": False, "error_code": "retry_media_expired", "error": "media expired"}),
    (404, {"success": False, "error": "No upload found for the given identifier"})])
def test_a_documented_404_makes_one_fresh_upload_under_a_new_key(db, short, monkeypatch, tmp_path, retry):
    api = Api(monkeypatch, retry=retry)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    text, _ = handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST), ("upload", FIRST + ":2")]   # ONE upload, a NEW Idempotency-Key
    assert "posted by a new upload" in text
    assert [s for s, _ in _shorts(db)] == ["unknown", "published"]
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


def test_a_newer_check_screen_revokes_the_older_confirmation(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, first = handler("shfind", db.run_key(RUN))
    _, second = handler("shfind", db.run_key(RUN))
    stale, _ = handler(*_not_there(first).split(":", 1))
    assert "already used or is no longer valid" in stale and api.posts == []
    handler(*_not_there(second).split(":", 1))
    assert api.posts == [("retry", FIRST)]


def test_two_taps_at_once_send_exactly_one_post(db, short, monkeypatch, tmp_path):
    """M2: two "Not there" answers reaching the coordinator at the same time (two chats, two processes): one holds the
    run's Short lease and sends; the other answers Already in progress (or finds it settled)."""
    import threading
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    api.post_delay = 0.5
    coord = _coordinator(db, tmp_path)
    said, gate = [], threading.Barrier(2)

    def tap():
        gate.wait()
        said.append(coord.repost_youtube_short(RUN))
    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(api.posts) == 1 and len(said) == 2
    assert any("has not finished; try again after" in x or "already settled" in x for x in said)
    assert [s for s, _ in _shorts(db)].count("published") == 1


def test_a_check_while_another_action_runs_answers_when_it_started_and_when_to_try_again(
        db, short, monkeypatch, tmp_path):
    """Review round 2 (L-b): its holder may have died, so the answer says when it started and when the lease ends,
    in the operator's zone, never that it "is running"."""
    import time
    from src.local_time import show
    api = Api(monkeypatch)
    started = time.time() - 120
    until = started + publisher.SHORT_LEASE_SECONDS
    db.set_setting(publisher.SHORT_LEASE_PREFIX + RUN, json.dumps({"owner": "other", "started": started,
                                                                   "until": until}))
    handler = _handler(db, _coordinator(db, tmp_path))
    text, _ = handler("shfind", db.run_key(RUN))
    assert (f"An action on this Short started at {show(started, '%H:%M %Z')} and has not finished; try again after "
            f"{show(until, '%H:%M %Z')}. Nothing was sent.") in text
    assert "is running" not in text and api.gets == []
    db.set_setting(publisher.SHORT_LEASE_PREFIX + RUN, json.dumps({"owner": "other", "until": 1.0}))   # expired
    text, _ = handler("shfind", db.run_key(RUN))
    assert "YouTube Short not found" in text


def test_a_young_being_sent_row_withholds_not_there_whatever_the_lease(db, short, monkeypatch, tmp_path):
    """Review round 3 (R3-2): a slow but steady fresh upload can stream past the 2,100 s lease while Upload-Post does
    not know its key yet (its documented not_found). Its row written before the POST counts as still sending for the
    upload's own worst case: the check screen says so with its start time in the operator's zone, offers no Not
    there, and a second Not there reached all the same sends nothing. After that, the row stays as an attempt of
    unknown outcome."""
    from datetime import UTC, datetime, timedelta
    from src.local_time import show
    api = Api(monkeypatch, status={FIRST: {"status": "failed", "results": []},
                                   FIRST + ":2": {"status": "not_found"}})
    db.set_setting(publisher.SHORT_LEASE_PREFIX + RUN, json.dumps({"owner": "first-tap", "started": 1.0,
                                                                   "until": 2.0}))   # the first Not there's: lapsed
    db.record_publication(short, RUN, "youtube-shorts", "unknown", {
        "error": "upload being sent", "request_id": FIRST + ":2", "last_status": "upload being sent",
        "caption": "Checked fixture"})
    sent = datetime.fromisoformat(db.list_publications(RUN)[-1]["created_at"]).timestamp()
    coord = _coordinator(db, tmp_path)
    handler = _handler(db, coord)
    text, rows = handler("shfind", db.run_key(RUN))
    assert "YouTube Short still being sent" in text, text
    assert f"it started at {show(sent, '%d %b %H:%M %Z')}" in text
    assert not any("shnot:" in b.get("callback_data", "") for b in _buttons(rows))
    said = coord.repost_youtube_short(RUN)
    assert "Nothing was sent: An upload of it is still being sent" in said, said
    assert api.posts == [] and [s for s, _ in _shorts(db)] == ["unknown", "unknown"]
    old = (datetime.now(UTC) - timedelta(seconds=publisher.SHORT_SENDING_SECONDS + 60)).isoformat()
    with db._conn() as conn:   # past the upload's own worst case: the row is evidence, no longer a running upload
        conn.execute("UPDATE publications SET created_at = ? WHERE id = ?", (old, db.list_publications(RUN)[-1]["id"]))
    text, rows = handler("shfind", db.run_key(RUN))
    assert "still being sent" not in text and "(outcome unknown: no answer was recorded)" in text, text
    assert "new upload" in text and "📤 Not there, post it" in _offered(rows)


def _being_sent(db, topic, age, **sender):
    """A fresh upload's row written before its POST, `age` seconds ago, naming its sender (review round 5)."""
    from datetime import UTC, datetime, timedelta
    db.record_publication(topic, RUN, "youtube-shorts", "unknown", {
        "error": "upload being sent", "request_id": FIRST + ":2", "last_status": "upload being sent",
        "caption": "Checked fixture", **sender})
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE id = ?",
                     ((datetime.now(UTC) - timedelta(seconds=age)).isoformat(), db.list_publications(RUN)[-1]["id"]))


@pytest.fixture
def lapsed(db, short, monkeypatch):
    """The first Not there's lease has lapsed; Upload-Post does not know the second upload's key yet."""
    db.set_setting(publisher.SHORT_LEASE_PREFIX + RUN, json.dumps({"owner": "first-tap", "started": 1.0, "until": 2.0}))
    return Api(monkeypatch, status={FIRST: {"status": "failed", "results": []}, FIRST + ":2": {"status": "not_found"}})


def test_a_live_sender_withholds_not_there_past_the_window(db, short, lapsed, tmp_path):
    """Review round 5: while the process sending the upload is alive (its pid AND creation identity), Not there is
    withheld whatever the row's age: here 3,500 s, past the 2,970 s window."""
    _being_sent(db, short, 3500, **publisher.short_sender())
    assert 3500 > publisher.SHORT_SENDING_SECONDS
    coord = _coordinator(db, tmp_path)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "YouTube Short still being sent" in text and "the process sending it is still running" in text, text
    assert not any("shnot:" in b.get("callback_data", "") for b in _buttons(rows))
    said = coord.repost_youtube_short(RUN)   # a forced Not there
    assert "Nothing was sent: An upload of it is still being sent" in said, said
    assert lapsed.posts == [] and [s for s, _ in _shorts(db)] == ["unknown", "unknown"]


def _dead_process():
    import subprocess
    import sys
    from src.process_state import identity
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        started = identity(proc.pid)
    finally:
        proc.kill()
        proc.wait(30)
    assert started and started != "unknown"
    return proc.pid, str(started)


@pytest.mark.parametrize("who", ["dead", "reused"])
def test_a_gone_sender_makes_the_row_an_attempt_of_unknown_outcome(db, short, lapsed, tmp_path, who):
    """Review round 5: a sender that is gone (a dead process, or its pid now another process: a different creation
    identity) is no longer sending, however young its row: it is listed as an attempt of unknown outcome and Not
    there is offered."""
    import os
    import socket
    pid, started = _dead_process() if who == "dead" else (os.getpid(), "1")
    _being_sent(db, short, 60, pid=pid, pid_started=started, host=socket.gethostname())
    text, rows = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "still being sent" not in text and "(outcome unknown: no answer was recorded)" in text, text
    assert "📤 Not there, post it" in _offered(rows)


def test_only_an_unreadable_sender_falls_back_to_the_window(db, short, lapsed, monkeypatch, tmp_path):
    """Review round 5: the 2,970 s window decides only when the sender cannot be told (here its process is
    unreadable); a row that ended unanswered is an attempt of unknown outcome at once."""
    from src import process_state
    _being_sent(db, short, 60, **publisher.short_sender())
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    handler = _handler(db, _coordinator(db, tmp_path))
    text, _ = handler("shfind", db.run_key(RUN))
    assert "still being sent" in text and "counts as an attempt of unknown outcome from" in text, text
    row = db.list_publications(RUN)[-1]
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE id = ?", ("2026-12-01T00:00:00+00:00", row["id"]))
    text, rows = handler("shfind", db.run_key(RUN))
    assert "still being sent" not in text and "📤 Not there, post it" in _offered(rows)


def test_an_action_that_raises_leaves_its_row_as_an_attempt_of_unknown_outcome(db, short, lapsed, monkeypatch,
                                                                                 tmp_path):
    """Review round 5: the sender's process lives on (a bot), but the action that wrote the row ended unanswered:
    the row is no longer one still being sent."""
    lapsed.status[FIRST] = {"status": "not_found"}
    lapsed.status.pop(FIRST + ":2")
    db.set_setting(publisher.SHORT_LEASE_PREFIX + RUN, "")
    coord = _coordinator(db, tmp_path)
    monkeypatch.setattr(coord.publisher, "publish_short", lambda envelope: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        coord.publisher.repost_short(coord.publisher.build_envelope())
    status, said = _shorts(db)[-1]
    assert status == "unknown" and said["last_status"] == "upload being sent" and said["ended"] is True
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "still being sent" not in text and "(outcome unknown: no answer was recorded)" in text, text


def test_a_database_error_after_the_post_answers_ends_the_row(db, short, monkeypatch, tmp_path):
    """Review round 6 (R6-1): the retry's POST answered, then the database raised while its answer was recorded. The
    row written before the POST is "ended" at once (its process lives on), so the check screen offers the usual
    choices, never "still being sent" until a restart; nothing is sent again."""
    import sqlite3
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    coord = _coordinator(db, tmp_path)
    real = db.record_publication

    def failing(*a, **k):
        if "retry scheduled" in json.dumps([a, k], default=str):
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(db, "record_publication", failing)
    with pytest.raises(sqlite3.OperationalError):
        coord.publisher.repost_short(coord.publisher.build_envelope())
    monkeypatch.setattr(db, "record_publication", real)
    status, said = _shorts(db)[-1]
    assert status == "unknown" and said["last_status"] == "retry being sent" and said["ended"] is True
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "still being sent" not in text, text
    assert "✅ It's on YouTube" in _offered(rows) and "📤 Not there, post it" in _offered(rows)
    assert api.posts == [("retry", FIRST)]


def test_post_short_now_says_upload_posts_failed_in_the_rulings_words(db, short, monkeypatch, tmp_path):
    """Review round 6 (R6-2): Post Short now's failed upload is Upload-Post's word ("says it failed", look in YouTube
    Studio), in its own words: never "not posted" as fact, never its answer dumped."""
    with db._conn() as conn:
        conn.execute("DELETE FROM publications WHERE channel = 'youtube-shorts'")
    api = Api(monkeypatch)
    api.upload_answer = (400, {"success": False, "error": "Daily upload limit reached", "limits": {"daily": 10}})
    said = _coordinator(db, tmp_path).post_youtube_short(RUN)
    assert "Upload-Post says the YouTube Short failed (Daily upload limit reached)." in said, said
    assert "look in YouTube Studio" in said and "not posted" not in said and "{" not in said
    assert api.posts == [("upload", FIRST)]


def test_the_sender_renews_its_lease_while_it_sends(db, short, monkeypatch, tmp_path):
    """Review round 5: the action's process renews its lease while the POST runs (every SHORT_LEASE_RENEW_SECONDS),
    its start kept; the lease goes when the action ends."""
    import time
    monkeypatch.setattr(publisher, "SHORT_LEASE_RENEW_SECONDS", 0.05)
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    lease, seen = publisher.SHORT_LEASE_PREFIX + RUN, []

    def slow(url, post=api.post, **k):
        seen.append(json.loads(db.get_setting(lease)))
        time.sleep(0.5)
        seen.append(json.loads(db.get_setting(lease)))
        return post(url, **k)
    monkeypatch.setattr(publisher.requests, "post", slow)
    _coordinator(db, tmp_path).repost_youtube_short(RUN)
    assert seen and seen[1]["until"] > seen[0]["until"]
    assert (seen[1]["owner"], seen[1]["started"]) == (seen[0]["owner"], seen[0]["started"])
    assert not db.get_setting(lease) and api.posts == [("retry", FIRST)]


def test_a_refused_retry_says_its_reason_once(db, short, monkeypatch, tmp_path):
    """Review round 5 (R5-1): the brackets give the code and Upload-Post's own words, never the sentence again."""
    Api(monkeypatch, retry=(400, {"success": False, "message": "Profile not connected", "details": {"profile": "x"}}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    assert "Nothing was sent: Upload-Post refused the retry (400: Profile not connected)." in said, said
    assert said.count("refused the retry") == 1 and "{" not in said


@pytest.mark.parametrize("kind", ["retry", "fresh"])
def test_a_server_error_says_unconfirmed_in_plain_words(db, short, monkeypatch, tmp_path, kind):
    """Review round 5: a 5xx on the retry or on the new upload is "unconfirmed", its reason Upload-Post's own words,
    never its answer dumped as a record."""
    if kind == "retry":
        api = Api(monkeypatch, retry=(502, {"success": False, "message": "Bad gateway", "error": {"code": "up"}}))
        code, words, how = 502, "Bad gateway", "Upload-Post's retry"
    else:
        api = Api(monkeypatch, retry=(404, {"success": False, "error_code": "retry_media_expired", "error": "gone"}))
        api.upload_answer = (500, {"success": False, "message": "Internal error", "trace": {"id": "t-1"}})
        code, words, how = 500, "Internal error", "a new upload"
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    assert f"YouTube Short unconfirmed after {how} (Upload-Post server error {code}: {words})." in said, said
    assert "{" not in said and "trace" not in said


@pytest.mark.parametrize("kind", ["retry", "fresh"])
@pytest.mark.parametrize("answer, words", [
    ({"status": "failed", "results": [{"platform": "youtube", "success": False, "error": "retryable"}]},
     "youtube: retryable"),
    ({"status": "failed", "message": "Video processing failed", "results": [{"platform": "youtube", "success": False}]},
     "Video processing failed"),
    ({"status": "failed", "results": [{"platform": "youtube", "success": False}]}, "status failed")])
def test_a_failed_retry_or_upload_gives_upload_posts_own_words_never_its_record(
        db, short, monkeypatch, tmp_path, kind, answer, words):
    """Review round 3 (R3-3): the bracketed reason is Upload-Post's message or error field, else its status; never
    its answer dumped as a record."""
    retry = ((200, {"success": True, "request_id": "up-retry-1"}) if kind == "retry" else
             (404, {"success": False, "error_code": "retry_media_expired", "error": "media expired"}))
    api = Api(monkeypatch, retry=retry, upload_status=answer)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    what = "its retry" if kind == "retry" else "the new upload"
    assert f"Upload-Post says {what} failed ({words})." in said, said
    assert "{" not in said and "'status'" not in said and "results" not in said
    assert api.posts[0] == ("retry", FIRST)


# ------------------------------------------------------------------ It's on YouTube: Undo (M1)
def _undo(rows):
    return next(b["callback_data"] for b in _buttons(rows) if b.get("callback_data", "").startswith("shundo:"))


def test_its_on_youtube_can_be_undone_within_its_time(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch)
    said = []
    handler = _handler(db, _coordinator(db, tmp_path, notes=said))
    text, rows = handler("shlive", db.run_key(RUN))
    assert f"Undo for {notifications.UNDO_SECONDS} s" in text
    undo = _undo(rows)
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM content_ledger WHERE run_id = ? AND platform = 'youtube-short'",
                            (RUN,)).fetchone()[0] == 1
    text, rows = handler(*undo.split(":", 1))
    assert "Undone" in text and [s for s, _ in _shorts(db)] == ["unknown", "undone", "unknown"]
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM content_ledger WHERE run_id = ? AND platform = 'youtube-short'",
                            (RUN,)).fetchone()[0] == 0
    assert "YouTube Short unconfirmed" in said[-1][0] and "You undid" in said[-1][0]   # its Needs-you item is back
    assert said[-1][1].get("group") == "needs"
    assert f"shfind:{db.run_key(RUN)}" in [b.get("callback_data") for b in _buttons(rows)]
    again, _ = handler(*undo.split(":", 1))
    assert "Already undone" in again and len(_shorts(db)) == 3 and api.posts == []
    assert posting_view.short_unsettled([{"status": s} for s, _ in _shorts(db)])


def test_its_on_youtube_is_final_after_its_undo_time(db, short, monkeypatch, tmp_path):
    Api(monkeypatch)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shlive", db.run_key(RUN))
    undo = _undo(rows)
    import time
    later = time.time() + notifications.UNDO_SECONDS + 1
    monkeypatch.setattr(main.time, "time", lambda: later)
    text, _ = handler(*undo.split(":", 1))
    assert "Too late to undo" in text and [s for s, _ in _shorts(db)] == ["unknown", "published"]
    text, _ = handler("shundo", f"{db.run_key(RUN)}:forged")
    assert "earlier answer" in text and [s for s, _ in _shorts(db)] == ["unknown", "published"]


def test_the_undo_is_registered_as_every_short_button_is():
    from src.telegram_bot import ONE_SHOT
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    assert SCREENS["shundo"][2] == "cposts:" and "shundo" in NOT_REPLAYABLE and "shundo" in ONE_SHOT
    source = (Path(main.__file__)).read_text(encoding="utf-8")
    assert source.count('"shundo": getattr(coordinator, "undo_youtube_short", None)') == 2


# ------------------------------------------------------------------ dry runs (L6) and bookkeeping (L7)
@pytest.mark.parametrize("why", ["config", "recorded", "simulated", "process"])
def test_a_dry_run_service_refuses_every_short_action_before_any_call(db, short, monkeypatch, tmp_path, why):
    if why == "config":
        monkeypatch.setattr(config, "BOT_RUNS_DRY", True, raising=False)
    elif why == "process":   # the bot's or daemon's own mode (runs_dry), whatever the database recorded
        monkeypatch.setattr(main.PipelineCoordinator, "runs_dry", True, raising=False)
    elif why == "recorded":
        db.set_setting(control.RUNS_DRY_KEY, "true")
    else:
        db.record_publication(short, RUN, "youtube-shorts", "simulated", {"privacy": "public"})
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    coord = _coordinator(db, tmp_path)
    handler = _handler(db, coord)
    before = _shorts(db)
    text, rows = handler("shfind", db.run_key(RUN))
    assert "Nothing was asked or sent" in text and not any("shnot:" in (b.get("callback_data") or "")
                                                            for b in _buttons(rows))
    assert "Nothing was asked or sent" in coord.youtube_short_live(RUN)
    assert "Nothing was asked or sent" in coord.repost_youtube_short(RUN)
    assert api.gets == [] and api.posts == [] and _shorts(db) == before


def test_a_run_you_promoted_on_a_dry_run_service_is_checked(db, short, monkeypatch, tmp_path):
    """Post for real promotes a run on a dry-run service: its Short went up for real, so it is checked as on a live
    service (main._may_post)."""
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True, raising=False)
    db.set_setting(main.PROMOTED_PREFIX + RUN, "2026-12-19T10:00:00+00:00")
    api = Api(monkeypatch)
    text, _ = _handler(db, _coordinator(db, tmp_path))("shfind", db.run_key(RUN))
    assert "YouTube Short not found" in text and api.gets


def test_published_bookkeeping_is_once_only(db, short, monkeypatch, tmp_path):
    """L7: the lookup, the daemon's re-check and an answer reaching a published Short together record one row, one
    voice note and one ledger entry."""
    Api(monkeypatch, history={FIRST: [{"platform": "youtube", "success": True, "post_url": SHORT_URL,
                                       "request_id": FIRST}]},
        status={FIRST: {"status": "completed", "results": [{"platform": "youtube", "success": True,
                                                            "post_url": SHORT_URL}]}})
    coord = _coordinator(db, tmp_path)
    notes = []
    monkeypatch.setattr(coord.publisher, "voice_posted_confirmed", lambda *a, **k: notes.append(a) or "")
    rows = coord.publisher.short_rows(RUN)
    payload = {"status": "published", "post_urls": {"youtube": SHORT_URL}, "request_id": FIRST}
    assert coord.publisher._short_published(RUN, rows, payload, "history") is not None
    assert coord.publisher._short_published(RUN, rows, payload, "status-recheck") is None
    assert coord.publisher.recheck_short(RUN)["status"] == "settled"
    assert coord.publisher.settle_short(RUN)["status"] == "settled"
    assert [s for s, _ in _shorts(db)] == ["unknown", "published"] and len(notes) == 1
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM content_ledger WHERE run_id = ? AND platform = 'youtube-short'",
                            (RUN,)).fetchone()[0] == 1


# ------------------------------------------------------------------ review round 2 (N1-N4, L-a, L-b, L-c)
def _raw(code, text):
    return SimpleNamespace(status_code=code, json=lambda: (_ for _ in ()).throw(ValueError("not json")), text=text)


ERROR_PAGES = {"502 page": lambda: _raw(502, "<html>Bad gateway</html>"),
               "429": lambda: Api._answer(429, {"success": False, "message": "Too many requests"}),
               "500": lambda: Api._answer(500, {"success": False, "error": "internal"})}


def _failing_for(api, monkeypatch, rid, page):
    get = api.get

    def failing(url, headers=None, params=None, timeout=None):
        if (params or {}).get("request_id") == rid:
            return page()
        return get(url, headers=headers, params=params, timeout=timeout)
    monkeypatch.setattr(publisher.requests, "get", failing)


@pytest.mark.parametrize("page", list(ERROR_PAGES))
def test_an_error_page_while_the_original_still_uploads_withholds_not_there(db, short, monkeypatch, tmp_path, page):
    """N1 (probe P1c): the original is still processing at Upload-Post, whose gateway answers an error page. That is
    no answer: Not there is withheld, and the tap sends nothing (it made an upload under :2 before)."""
    api = Api(monkeypatch, status={FIRST: {"status": "processing", "results": []}})
    _failing_for(api, monkeypatch, FIRST, ERROR_PAGES[page])
    coord = _coordinator(db, tmp_path)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "not confirmed" in text and "could not be asked" in text
    assert not any("shnot:" in (b.get("callback_data") or "") for b in _buttons(rows))
    assert "Nothing was sent" in coord.repost_youtube_short(RUN) and api.posts == []


@pytest.mark.parametrize("page", list(ERROR_PAGES))
def test_an_error_page_at_the_tap_sends_nothing(db, short, monkeypatch, tmp_path, page):
    """N1 (probe P1): the check screen read a failed original and offered Not there; at the tap Upload-Post answers
    an error page. Nothing is uploaded or retried."""
    api = Api(monkeypatch)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    token = _not_there(rows)
    _failing_for(api, monkeypatch, FIRST, ERROR_PAGES[page])
    text, _ = handler(*token.split(":", 1))
    assert "Nothing was sent" in text and api.posts == []
    assert [s for s, _ in _shorts(db)] == ["unknown"]


def test_an_error_answer_is_never_no_platform_result(db, short, monkeypatch, tmp_path):
    """N1 (probe P1b): a 429 on every lookup is not "asked", not complete, and never root_empty."""
    api = Api(monkeypatch)
    _failing_for(api, monkeypatch, FIRST, ERROR_PAGES["429"])
    found = _coordinator(db, tmp_path).publisher.find_short(RUN)
    assert found["status"] == "not_found" and found["asked"] is False
    assert found["complete"] is False and found["root_empty"] is False


def test_the_documented_404_is_upload_posts_no_such_upload(db, short, monkeypatch, tmp_path):
    """The status endpoint's documented "no such upload" (HTTP 404, status not_found) is an answer: the original
    holds no platform result, so Not there goes straight to one fresh upload."""
    api = Api(monkeypatch)
    _failing_for(api, monkeypatch, FIRST, lambda: Api._answer(404, {
        "request_id": FIRST, "status": "not_found", "message": "No upload request found with this ID"}))
    coord = _coordinator(db, tmp_path)
    found = coord.publisher.find_short(RUN)
    assert found["root_empty"] is True and found["complete"] is True
    handler = _handler(db, coord)
    _, rows = handler("shfind", db.run_key(RUN))
    handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("upload", FIRST + ":2")]


def test_a_request_that_could_not_be_read_withholds_not_there(db, short, monkeypatch, tmp_path):
    """N2 (probe P3): a failed retry R1 answers, the original's history and status both time out. The original, the
    one Upload-Post retries, was never read: not complete, so Check again, never Not there."""
    db.record_publication(short, RUN, "youtube-shorts", "failed",
                          {"error": "quota", "request_id": "up-retry-2", "retry_of": FIRST})
    api = Api(monkeypatch, status={"up-retry-2": {"status": "failed", "results": [
        {"platform": "youtube", "success": False, "error": "quota"}]}})
    get = api.get

    def partial(url, headers=None, params=None, timeout=None):
        if (params or {}).get("request_id") == FIRST:
            raise publisher.requests.ConnectionError("reset")
        return get(url, headers=headers, params=params, timeout=timeout)
    monkeypatch.setattr(publisher.requests, "get", partial)
    coord = _coordinator(db, tmp_path)
    found = coord.publisher.find_short(RUN)
    assert found["complete"] is False and "could not be asked about 1 of the 2 uploads" in found["note"]
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    assert "🔎 Check again" in _offered(rows) and not any("shnot:" in (b.get("callback_data") or "")
                                                          for b in _buttons(rows))
    assert "Nothing was sent" in coord.repost_youtube_short(RUN) and api.posts == []


def test_after_an_undo_following_a_retry_not_there_retries_the_original(db, short, monkeypatch, tmp_path):
    """N3 (probe P4): the retry R1's row names its original; "It's on YouTube" and its Undo keep that, so the next Not
    there retries the original upload, never R1."""
    db.record_publication(short, RUN, "youtube-shorts", "unknown",
                          {"error": "poll", "request_id": "up-retry-2", "retry_of": FIRST})
    api = Api(monkeypatch, status={"up-retry-2": {"status": "failed", "results": [
        {"platform": "youtube", "success": False, "error": "x"}]}},
        retry=(200, {"success": True, "request_id": "up-retry-9"}))
    coord = _coordinator(db, tmp_path)
    handler = _handler(db, coord)
    _, rows = handler("shlive", db.run_key(RUN))
    assert _shorts(db)[-1][1]["retry_of"] == FIRST
    handler(*_undo(rows).split(":", 1))
    assert _shorts(db)[-1][1]["retry_of"] == FIRST and coord.publisher.short_root(RUN) == FIRST
    _, rows = handler("shfind", db.run_key(RUN))
    handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST)]


def test_the_root_follows_a_retry_id_back_to_its_original(db, short):
    """N3: a row carrying a retry's id alone (written before rows kept retry_of) still leads to the original."""
    db.record_publication(short, RUN, "youtube-shorts", "unknown",
                          {"error": "poll", "request_id": "up-retry-2", "retry_of": FIRST})
    db.record_publication(short, RUN, "youtube-shorts", "unknown", {"error": "x", "request_id": "up-retry-2"})
    assert MetaPublisher(db=db, publishers=[]).short_root(RUN) == FIRST


def test_a_failed_retry_is_told_in_the_rulings_words_and_the_next_check_lists_the_attempts(
        db, short, monkeypatch, tmp_path):
    """N4 (probe P5): Upload-Post's "failed" is not YouTube refusing it (17 Dec). The reply never says "not posted";
    the next check screen lists each attempt sent, with its time in the operator's zone and Upload-Post's last word.
    Not there is offered again (decision 2) and retries the original again."""
    import re
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}),
              upload_status={"status": "failed", "results": [{"platform": "youtube", "success": False,
                                                              "error": "retryable"}]})
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    assert "Upload-Post says its retry failed" in said and "look in YouTube Studio before you answer" in said
    assert "not posted" not in said
    api.retry = (200, {"success": True, "request_id": "up-retry-2"})
    api.status[FIRST] = {"status": "failed", "results": [{"platform": "youtube", "success": False,
                                                          "retried_in": {"request_id": "up-retry-1",
                                                                         "success": False}}]}
    text, rows = handler("shfind", db.run_key(RUN))
    stamp = r"\d\d [A-Z][a-z]{2} \d\d:\d\d [A-Z]{2,5}"
    assert re.search(rf"Sent twice: upload {stamp} \(unknown, retryable\); retry {stamp} \(failed\)\.", text), text
    assert "That is not YouTube refusing it" in text
    handler(*_not_there(rows).split(":", 1))
    assert api.posts == [("retry", FIRST), ("retry", FIRST)]


def test_a_refused_retry_says_nothing_was_sent(db, short, monkeypatch, tmp_path):
    api = Api(monkeypatch, retry=(400, {"success": False, "error": "bad request"}))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    assert "Nothing was sent: Upload-Post refused the retry" in said and api.posts == [("retry", FIRST)]


def test_the_lease_outlasts_the_longest_short_action():
    """L-b (probe P6): lookup, upload, poll and its last read, with a margin; at least 2,100 s."""
    longest = (publisher.LOOKUP_BUDGET + publisher.UPLOAD_TIMEOUT + publisher.UPLOAD_POLL_TIMEOUT
               + publisher.STATUS_GET_TIMEOUT)
    assert publisher.SHORT_LEASE_SECONDS >= max(2100.0, longest + 60)
    assert UploadPostPublisher(api_key="k", user="u").poll_timeout == publisher.UPLOAD_POLL_TIMEOUT


def test_an_undo_moves_the_posted_receipt_back_too(db, short, monkeypatch, tmp_path):
    """L-c: "Every part it missed is now posted" (Info) never stands beside the Short's unconfirmed item."""
    Api(monkeypatch)
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shlive", db.run_key(RUN))
    notifications.post(db, notifications.INFO, f"posted:{RUN}", "Posted",
                       "Every part it missed is now posted. Posting has its links.", run=RUN, replace=True)
    handler(*_undo(rows).split(":", 1))
    item = notifications.open_item(db, f"posted:{RUN}")
    assert item["section"] == notifications.NEEDS and "unconfirmed again" in item["body"]


def test_post_short_now_refuses_on_a_dry_run_service(db, short, monkeypatch, tmp_path):
    """L-a: Post Short now refuses before any call, as every other Short action."""
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True, raising=False)
    api = Api(monkeypatch)
    assert "Nothing was asked or sent" in _coordinator(db, tmp_path).post_youtube_short(RUN)
    assert api.gets == [] and api.posts == []


def test_a_dry_daemon_without_post_scheduling_refuses_every_short_action(db, short, monkeypatch, tmp_path):
    """Review round 3 (R3-1): with POST_SCHEDULING=false the daemon never sets only_promoted (it stays False, as
    __init__ leaves it), so a guard reading it took a dry-run daemon for a live one. The mode is now set at every
    start, and the process saying dry is enough, whatever the database recorded."""
    import apscheduler.schedulers.blocking as blocking
    from tests import test_daemon_wiring as wiring
    wiring.FakeScheduler.instances.clear()   # tests/test_daemon_wiring.py's harness: a scheduler that stops at once
    monkeypatch.setattr(blocking, "BlockingScheduler", wiring.FakeScheduler)
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda *a, **k: None,
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    started = SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None, post_due=lambda: None,
                              audio_engine=SimpleNamespace(voice_quota=lambda: None), confirm_posted=None,
                              confirm_not_posted=None, simulate_publish=None)
    real = main.PipelineCoordinator
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: started)
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: wiring._stand_in_handler())
    monkeypatch.setattr(main, "is_paused", lambda db_: False)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    monkeypatch.setattr(main, "POST_SCHEDULING", False)
    assert main.main(["daemon", "--dry-run", "--time", "07:00"]) == 0
    assert started.runs_dry is True and not getattr(started, "only_promoted", False)
    db.set_setting(control.RUNS_DRY_KEY, "false")            # whatever the database says, the process is dry
    monkeypatch.setattr(main, "PipelineCoordinator", real)   # the Short actions are the real coordinator's
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    coord = _coordinator(db, tmp_path)
    coord.only_promoted, coord.runs_dry = False, started.runs_dry   # as main leaves them without POST_SCHEDULING
    handler = _handler(db, coord)
    text, rows = handler("shfind", db.run_key(RUN))
    assert "Nothing was asked or sent" in text and not any("shnot:" in (b.get("callback_data") or "")
                                                            for b in _buttons(rows))
    for said in (coord.youtube_short_live(RUN), coord.repost_youtube_short(RUN), coord.post_youtube_short(RUN)):
        assert "Nothing was asked or sent" in said
    assert api.gets == [] and api.posts == [] and [s for s, _ in _shorts(db)] == ["unknown"]
