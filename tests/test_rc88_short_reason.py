"""rc88 (production, 22 Dec): a YouTube Short that Upload-Post reported failed showed the operator only "Upload-Post
says it failed: status completed", twice, the second time after "Not there, post it". Upload-Post's status answer was
"completed" with the youtube result's success False and its reason in error_code / error_message, keys its words were
never read from; the message said YouTube's daily upload limit for Upload-Post's project was reached and a retry before
its reset fails again. Now every Short surface carries that sentence (never a link or the account's e-mail address in
the same record), says when the limit resets in the operator's zone, and withholds "Not there, post it" until then.

The fixture answer is shaped like production's (its e-mail address replaced with a placeholder); the HTTP client is
faked as in the 19 Dec Short tests: no network, nothing is posted."""
import html
import time
from datetime import UTC, datetime

from src import posting_view, publisher
from src.local_time import show
import pytest
import test_short_repost_2026_12_19 as base
from test_short_repost_2026_12_19 import FIRST, RUN, Api, _buttons, _coordinator, _handler, _not_there

short = base.short   # the 19 Dec fixture: a posted Reel whose Short went "unknown" under its first key
needs_short = pytest.mark.usefixtures("short")

LIMIT_CODE = "youtube_project_daily_upload_limit_reached"
EMAIL = "someone@example.com"


def _limited(reset: float) -> dict:
    """Upload-Post's status answer for a Short refused for the daily limit, resetting at `reset` (epoch seconds)."""
    at = datetime.fromtimestamp(reset, UTC).strftime("%Y-%m-%d %H:%M")
    return {"status": "completed", "completed": 1, "total": 1, "results": [{
        "platform": "youtube", "success": False, "account": EMAIL, "error_code": LIMIT_CODE,
        "error_message": ("YouTube's daily upload limit for Upload-Post's Google Cloud project has been reached. It "
                          f"resets at midnight Pacific Time ({at} UTC); see https://docs.upload-post.com/limits. "
                          "Retrying before then fails again.")}]}


def _reset_in(hours: float) -> float:
    return (int(time.time() // 60) * 60) + hours * 3600   # whole minutes, as the message names them


def test_the_reason_is_its_first_two_sentences_without_links_or_addresses():
    said = publisher.upload_post_said(_limited(_reset_in(6)))
    assert said == ("youtube: YouTube's daily upload limit for Upload-Post's Google Cloud project has been reached. "
                    f"It resets at midnight Pacific Time ({datetime.fromtimestamp(_reset_in(6), UTC):%Y-%m-%d %H:%M} "
                    "UTC).")
    assert publisher.upload_post_said({"status": "completed", "results": [
        {"platform": "youtube", "success": False, "error_message": f"Account {EMAIL} refused (https://x.y/z)"}]}) \
        == "youtube: Account refused"
    reset = _reset_in(6)
    assert publisher.daily_limit_until(_limited(reset)) == reset
    unnamed = {"results": [{"platform": "youtube", "success": False, "error_code": LIMIT_CODE,
                            "error_message": "Daily limit reached."}]}
    noon_utc = datetime(2026, 12, 22, 12, 0, tzinfo=UTC).timestamp()   # 04:00 in Los Angeles
    assert publisher.daily_limit_until(unnamed, now=noon_utc) == datetime(2026, 12, 23, 8, 0, tzinfo=UTC).timestamp()
    assert publisher.daily_limit_until({"results": [{"platform": "youtube", "success": False,
                                                     "error_code": "retryable"}]}) is None


@needs_short
def test_a_failed_retry_says_upload_posts_reason_and_when_to_retry(db, monkeypatch, tmp_path):
    reset = _reset_in(6)
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}), upload_status=_limited(reset))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    said = html.unescape(said)
    when = show(reset, "%H:%M %Z on %d %b")
    assert "Upload-Post says its retry failed (youtube: YouTube's daily upload limit for Upload-Post's Google Cloud " \
           "project has been reached.)." in said, said
    assert "UTC" not in said and said.count("resets at") == 1   # round 2 (N4): the reset once, in operator time
    assert f"it resets at {when}, and a retry before then fails again." in said
    assert "status completed" not in said and EMAIL not in said and "http" not in said
    assert "not YouTube refusing it" not in said   # YouTube's own limit: the ruling's advice would mislead
    stored = [p for p in db.list_publications(RUN) if p["channel"] == "youtube-shorts"][-1]
    assert stored["status"] == "failed" and EMAIL not in stored["response_payload_json"]

    # The next check: its reason and reset said, "Not there, post it" withheld until then, Check again offered
    text, rows = handler("shfind", db.run_key(RUN))
    text = html.unescape(text)
    assert "Upload-Post's last word: youtube: YouTube's daily upload limit for Upload-Post's Google Cloud project " \
           "has been reached." in text, text
    assert "UTC" not in text and text.count("resets at") == 1   # round 2 (N4): the reset once, in operator time
    assert f"it resets at {when}" in text and f"Not there, post it is not offered: before {when} it fails" in text
    labels = [b["text"] for b in _buttons(rows)]
    assert "📤 Not there, post it" not in labels and "🔎 Check again" in labels
    assert all(len(label) <= 28 for label in labels)
    assert "That is not YouTube refusing it" not in text and EMAIL not in text

    # A stale confirmation reaching the repost before the reset sends nothing
    posts = list(api.posts)
    assert _coordinator(db, tmp_path).repost_youtube_short(RUN).startswith("▶️ Nothing was sent.")
    assert api.posts == posts


@needs_short
def test_after_the_reset_not_there_is_offered_again(db, monkeypatch, tmp_path):
    reset = _reset_in(-1)   # the limit the record names has reset already
    Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}), upload_status=_limited(reset))
    handler = _handler(db, _coordinator(db, tmp_path))
    _, rows = handler("shfind", db.run_key(RUN))
    said, _ = handler(*_not_there(rows).split(":", 1))
    assert "daily upload limit" in said and "it resets at" not in said
    text, rows = handler("shfind", db.run_key(RUN))
    text = html.unescape(text)
    assert "Upload-Post's last word: youtube: YouTube's daily upload limit" in text
    assert "📤 Not there, post it" in [b["text"] for b in _buttons(rows)]


@needs_short
def test_the_approval_notice_says_it_too(db, monkeypatch, tmp_path):
    """Post Short now (and the approval's own Short upload, which reads the same outcome): the reason and the reset."""
    with db._conn() as conn:
        conn.execute("DELETE FROM publications WHERE channel = 'youtube-shorts'")
    reset = _reset_in(6)
    api = Api(monkeypatch, upload_status=_limited(reset))
    api.keys.append(FIRST)   # the upload's own key is asked for its status
    said = html.unescape(_coordinator(db, tmp_path).post_youtube_short(RUN))
    assert "Upload-Post says the YouTube Short failed (youtube: YouTube's daily upload limit" in said, said
    assert f"it resets at {show(reset, '%H:%M %Z on %d %b')}" in said and "status completed" not in said
    assert posting_view.short_last_words(db, RUN)[1] == reset


@needs_short
def test_the_status_re_check_keeps_the_reason_and_the_reset(db, monkeypatch, tmp_path):
    """Review round 1 (R1, the reviewer's probe): an "unknown" Short the automatic status re-check finds refused for
    the daily limit records Upload-Post's words and the reset, so its notice says both, the next check says them and
    "Not there, post it" is withheld until then (it was offered, and a retry went out to fail again)."""
    reset = _reset_in(6)
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}), upload_status=_limited(reset))
    api.keys.append(FIRST)   # the first upload's status answer is the refusal
    notes = []
    coord = _coordinator(db, tmp_path, notes)
    coord.recheck_shorts()
    row = [p for p in db.list_publications(RUN) if p["channel"] == "youtube-shorts"][-1]
    assert row["status"] == "failed" and EMAIL not in row["response_payload_json"]
    words, until = posting_view.short_last_words(db, RUN)
    assert words.startswith("youtube: YouTube's daily upload limit") and until == reset
    when = show(reset, "%H:%M %Z on %d %b")
    said = html.unescape(next(text for text, _ in notes if "YouTube Short failed" in text))
    assert "Upload-Post says it failed: youtube: YouTube's daily upload limit" in said, said
    assert f"it resets at {when}" in said and "completed" not in said
    assert "UTC" not in said and said.count("resets at") == 1   # round 2 (N4)
    text, rows = _handler(db, coord)("shfind", db.run_key(RUN))
    labels = [b["text"] for b in _buttons(rows)]
    assert "📤 Not there, post it" not in labels and f"it resets at {when}" in html.unescape(text)
    assert api.posts == []


def test_a_reset_with_no_time_named_counts_from_the_refusal():
    """Review round 1 (O4): read after midnight Pacific, a refusal made before it resets at that midnight, not the
    next one."""
    before = datetime(2026, 12, 22, 7, 30, tzinfo=UTC)   # 23:30 in Los Angeles, 21 Dec
    body = {"results": [{"platform": "youtube", "success": False, "error_code": LIMIT_CODE,
                         "error_message": "Daily limit reached.", "upload_timestamp": before.isoformat()}]}
    read = datetime(2026, 12, 22, 9, 0, tzinfo=UTC).timestamp()   # 01:00 in Los Angeles, 22 Dec
    assert publisher.daily_limit_until(body, now=read) == datetime(2026, 12, 22, 8, 0, tzinfo=UTC).timestamp()
    body["results"][0].pop("upload_timestamp")
    assert publisher.daily_limit_until(body, now=read) == datetime(2026, 12, 23, 8, 0, tzinfo=UTC).timestamp()


def test_a_reason_keeps_its_cause_and_no_link_leftovers():
    assert publisher.platform_words({"error": "Media upload failed. The aspect ratio is not supported. Try 9:16."}) \
        == "Media upload failed. The aspect ratio is not supported."
    assert publisher.platform_words({"error": "Refused (see https://x.y/z). Ask again tomorrow."}) \
        == "Refused. Ask again tomorrow."
    assert publisher.platform_words({"error": "Visit www.x.com/help. Retry."}) == "Retry."   # round 2 (N3)
