"""rc89 (production, 22 Dec): an episode read as fully posted on Posting while its YouTube Short had failed twice, and
after "Not there, post it" the card stood unchanged, its button still there, for 10 s and more.

Posting's list and the episode's card now say where the Short is, from its publications rows as production writes them
(said and retry_after since rc88; before it, only an "error" that holds Upload-Post's whole answer, the account's
e-mail address included). The tap shows the sending card before anything is asked or sent. No network."""
import html
import json
import re
import time
from datetime import UTC, datetime, timedelta

import pytest
import test_short_repost_2026_12_19 as base
from test_posting_panel import _booked
from test_short_repost_2026_12_19 import FIRST, RUN, SHORT_URL, Api, _coordinator, _handler, _not_there
from test_ui01d_operator_messages_leave import make_bot

from src import config, control, posting_view, publisher
from src.local_time import show

short = base.short
EMAIL = "someone@example.com"
LIMIT = "youtube_project_daily_upload_limit_reached"
OLD_ERROR = ("Upload-Post reported no successful platform: {'status': 'completed', 'results': [{'platform': 'youtube', "
             f"'success': False, 'account': '{EMAIL}', 'error_code': '%s', 'error_message': 'x'}}]}}")


@pytest.fixture
def episode(db, tmp_path, monkeypatch):
    """A booked episode (Reel, Stories, carousel) of a live service that posts Shorts."""
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    run_id, reel, slot = _booked(db, tmp_path)

    class Episode:
        def posted(self):
            db.update_run(run_id, "published")
            db.update_scheduled_post(reel, "published", detail={"posted_at": slot.isoformat()})
            db.record_publication(self.topic, run_id, "upload-post", "published",
                                  {"post_urls": {"facebook": "https://f/1", "instagram": "https://i/1"}})

        topic = db.get_run(run_id)["topic_id"]

        def row(self, status, **payload):
            db.record_publication(self.topic, run_id, "youtube-shorts", status, payload)

        def line(self):
            """Posting's line for the Short, "" when it has none."""
            text = html.unescape(control.posting_panel(db)[0])
            lines = [x.strip() for x in text.splitlines()]
            found = [x for x in lines if x.startswith("▶️ YouTube Short")]
            assert len(found) <= 1
            if found:   # beside its Reel, before the Stories
                assert lines[lines.index(found[0]) - 1].startswith("🎬 Reel"), text
            return found[0] if found else ""

        def card(self):
            text, rows = control.posting_episode(db, run_id)
            assert all(len(b["text"]) <= 28 for row in rows for b in row)
            return html.unescape(text), [b["callback_data"].partition(":")[0] for row in rows for b in row]
    ep = Episode()
    ep.run_id, ep.reel, ep.db = run_id, reel, db
    return ep


def test_it_goes_with_a_booked_reel_and_is_not_counted_as_a_post_of_its_own(episode, db):
    assert episode.line() == "▶️ YouTube Short 🗓 goes with the Reel"
    assert "YouTube Short: goes with the Reel" in episode.card()[0]
    head = control.posting_panel(db)[0].splitlines()[1]
    assert "still to post: 1 Reel" in head and "Short" not in head


def test_no_line_where_no_short_goes(episode, db, monkeypatch):
    db.update_scheduled_post(episode.reel, "cancelled", detail={"reason": "cancelled by the operator"})
    assert episode.line() == ""
    db.update_scheduled_post(episode.reel, "pending")
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)
    assert episode.line() == "" and "YouTube Short" not in episode.card()[0]


def test_it_is_being_sent_while_its_reel_is_up_and_its_booking_open(episode, db):
    """main._post_one_due settles the Reel's booking only after publish_run, which uploads the Short last."""
    db.update_run(episode.run_id, "published")
    assert episode.line().endswith("📤 sending now")
    db.update_scheduled_post(episode.reel, "published", detail={})
    assert episode.line().endswith("not posted")


def test_posted_with_its_link_on_the_card(episode):
    episode.posted()
    episode.row("published", post_urls={"youtube": SHORT_URL})
    assert episode.line() == "▶️ YouTube Short ✅ posted"
    assert SHORT_URL in episode.card()[0] and "no link was kept" not in episode.card()[0]


def test_posted_without_a_link_says_so(episode):
    episode.posted()
    episode.row("published", post_urls={}, confirmed_by="operator")
    assert "YouTube Short: posted (no link was kept)" in episode.card()[0]


def test_failed_twice_for_the_daily_limit_says_so_and_when_to_retry(episode):
    """Production's rows of 22 Dec, as rc88 writes them."""
    episode.posted()
    until = (time.time() // 60) * 60 + 6 * 3600
    said = "youtube: YouTube's daily upload limit for Upload-Post's Google Cloud project has been reached."
    for _ in range(2):
        episode.row("failed", error=f"Upload-Post reported no successful platform: {said}", said=said,
                    retry_after=until, request_id="r:youtube-short")
    when = show(until, "%H:%M %Z on %d %b")
    assert episode.line() == f"▶️ YouTube Short ❌ failed: YouTube's daily upload limit; retry after {when}"
    text, buttons = episode.card()
    assert f"YouTube Short: failed: YouTube's daily upload limit; retry after {when}" in text and "shfind" in buttons


@pytest.mark.parametrize("hours, words", [(5, "; retry after "), (-5, ", which has reset since")])
def test_a_row_from_before_rc88_gives_the_reset_its_text_names(episode, db, hours, words):
    """Production's two rows of 22 Dec: no retry_after, and Upload-Post's whole answer in "error"."""
    episode.posted()
    reset = (time.time() // 60) * 60 + hours * 3600
    named = datetime.fromtimestamp(reset, UTC).strftime("%Y-%m-%d %H:%M")
    error = (OLD_ERROR % LIMIT).replace("'x'", f'"It resets at midnight Pacific Time ({named} UTC); see https://x.y"')
    episode.row("failed", error=error)
    at = show(reset, "%H:%M %Z on %d %b") if hours > 0 else ""
    assert episode.line() == f"▶️ YouTube Short ❌ failed: YouTube's daily upload limit{words}{at}"
    # and the re-post waits for it, on the check screen and in the publisher alike
    assert posting_view.short_last_words(db, episode.run_id)[1] == (reset if hours > 0 else None)
    said = publisher.MetaPublisher(db=db, publishers=[]).short_rows(episode.run_id)[-1]["said"]
    assert said["retry_after"] == reset


def test_a_reset_that_has_passed_names_no_time(episode):
    episode.posted()
    episode.row("failed", said="youtube: limit", retry_after=time.time() - 60)
    assert episode.line().endswith("failed: YouTube's daily upload limit, which has reset since")


@pytest.mark.parametrize("payload, words", [
    ({"error": OLD_ERROR % LIMIT}, "failed: YouTube's daily upload limit"),
    ({"error": OLD_ERROR % "retryable"}, "Upload-Post says it failed, with no reason given"),
    ({"error": f"refused for {EMAIL}"}, "Upload-Post says it failed: refused for"),
    ({"error": "x", "said": "status completed"}, "Upload-Post says it failed, with no reason given"),
    ({"error": "x", "said": "youtube: The video is a duplicate."},
     "Upload-Post says it failed: The video is a duplicate"),
    ({}, "Upload-Post says it failed, with no reason given"),
])
def test_a_row_from_before_rc88_and_any_other_reason(episode, payload, words):
    episode.posted()
    episode.row("failed", **payload)
    assert episode.line() == f"▶️ YouTube Short ❌ {words}"
    text = control.posting_panel(episode.db)[0] + episode.card()[0]
    assert EMAIL not in text and "{" not in text


def test_a_long_reason_is_cut_at_a_word_and_an_unreadable_payload_breaks_nothing(episode, db):
    episode.posted()
    episode.row("failed", said="youtube: " + "the video was refused because " * 12)
    assert episode.line().endswith("…") and len(episode.line()) < 150
    with db._conn() as conn:
        conn.execute("UPDATE publications SET response_payload_json = 'not json' WHERE channel = 'youtube-shorts'")
    assert "no reason given" in episode.line() and "no reason given" in episode.card()[0]


def test_an_unknown_outcome_is_not_found_yet_and_a_send_in_flight_is_sending(episode, db):
    episode.posted()
    episode.row("unknown", error="no answer", last_status="retryable")
    assert episode.line() == "▶️ YouTube Short ❓ not found yet: check YouTube"
    assert posting_view.SHORT_UNCONFIRMED in episode.card()[0]
    episode.row("unknown", error="upload being sent", last_status="upload being sent", **publisher.short_sender())
    assert episode.line().endswith("📤 sending now") and "YouTube Short: sending now" in episode.card()[0]


def test_upload_posts_retry_is_sending_only_while_its_action_lives(episode, db):
    episode.posted()
    episode.row("unknown", request_id="new", retry_of="old", last_status="retry scheduled")
    lease = publisher.SHORT_LEASE_PREFIX + episode.run_id
    assert "not found yet" in episode.line()
    db.set_setting(lease, json.dumps({"owner": "a", "until": time.time() + publisher.SHORT_LEASE_SECONDS}))
    assert episode.line().endswith("sending now")
    db.set_setting(lease, json.dumps({"owner": "a", "until": time.time() + publisher.SHORT_LEASE_SECONDS - 600}))
    assert "not found yet" in episode.line()   # its process died 10 minutes ago: the lease is no longer renewed


def test_a_full_page_of_long_reasons_fits_one_telegram_message(db, monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    tid = db.list_all_topics()[0]["id"]
    for n in range(control.LIST_PAGE):
        run = f"run_{n}"
        db.create_run(run, tid)
        db.update_run(run, "published", script_payload={"title": "A long hook title for an episode " * 3})
        for kind in ("reel", "story", "carousel"):
            post = db.add_scheduled_post(run, kind, (datetime.now(UTC) - timedelta(days=n)).isoformat(), [])
            db.update_scheduled_post(post if isinstance(post, int) else post["id"], "published", detail={})
        db.record_publication(tid, run, "youtube-shorts", "failed", {"said": "youtube: " + "refused as it is " * 20})
    text = control.posting_panel(db)[0]
    assert text.count("YouTube Short ❌") == control.LIST_PAGE
    assert len(re.sub(r"<[^>]+>", "", text).encode("utf-16-le")) // 2 < 4096


# --- 2: the tap says at once that it is being sent, with its button gone ----------------------------------------------

def _tap(mid, data):
    return {"update_id": 9, "callback_query": {"id": "q9", "data": data, "from": {"id": 7},
                                               "message": {"message_id": mid, "chat": {"id": 100}}}}


def _labels(message):
    return [b["text"] for row in json.loads(message["reply_markup"])["inline_keyboard"] for b in row]


@pytest.mark.usefixtures("short")
def test_not_there_shows_the_sending_card_before_anything_is_asked_or_sent(db, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    api = Api(monkeypatch, retry=(200, {"success": True, "request_id": "up-retry-1"}))
    coord = _coordinator(db, tmp_path)
    handler = _handler(db, coord)
    _, rows = handler("shfind", db.run_key(RUN))
    data = _not_there(rows)
    bot, fake, dash = make_bot(db, monkeypatch)
    asked, seen = len(api.gets), []

    def watched(action, args):
        seen.append((dict(fake.messages[dash]), len(api.gets) - asked, len(api.posts)))
        return handler(action, args)
    bot._process_update(_tap(dash, data), watched)
    card, gets, posts = seen[0]
    assert card["text"].startswith("📤 <b>Sending the YouTube Short</b>") and (gets, posts) == (0, 0)
    assert "📤 Not there, post it" not in _labels(card) and "shnot:" not in card["reply_markup"]
    assert "🏠 Dashboard" in _labels(card)
    assert "YouTube Short posted by Upload-Post's retry" in fake.messages[dash]["text"]   # then its answer, in place
    assert [p[0] for p in api.posts] == ["retry"] and api.posts[0][1] == FIRST

    # a second tap that was already on its way: its confirmation is used, so nothing more is sent
    bot._process_update(_tap(dash, data), handler)
    assert "Nothing was sent" in fake.messages[dash]["text"] and len(api.posts) == 1


def test_the_send_still_runs_once_when_the_sending_card_cannot_be_drawn(db, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)
    monkeypatch.setattr(posting_view, "short_sending_screen", lambda *a: (_ for _ in ()).throw(ValueError("no run")))
    ran = []
    bot._process_update(_tap(dash, "shnot:k1:tok"), lambda a, t: ran.append((a, t)) or ("Done.", [[control.HOME]]))
    assert ran == [("shnot", "k1:tok")] and fake.messages[dash]["text"].startswith("Done.")


def test_a_post_short_now_without_its_confirmation_only_asks(db, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)
    seen = []
    bot._process_update(_tap(dash, "ytshort:k1"),
                        lambda a, t: seen.append(fake.messages[dash]["text"]) or ("Post Short now?", [[control.HOME]]))
    assert "Sending the YouTube Short" not in seen[0]


# --- fix round 1: the answer never lands on another screen, and a restart is not silent ------------------------------

def _elsewhere(bot, dash):
    """The operator opens another screen while the send runs, as poll_once records a tap."""
    bot._panel_revisions[dash] = bot._panel_revisions.get(dash, 0) + 1
    bot.show_navigation_panel(dash, "📋 Queue", [[control.HOME]])


@pytest.mark.usefixtures("short")
@pytest.mark.parametrize("posted", [True, False])
def test_a_late_result_goes_to_a_notice_when_another_screen_is_open(db, monkeypatch, posted):
    from src import notifications
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)

    def send(action, args):
        _elsewhere(bot, dash)
        if posted:
            db.record_publication(db.get_run(RUN)["topic_id"], RUN, "youtube-shorts", "published",
                                  {"post_urls": {"youtube": SHORT_URL}})
        notifications.resolve(db, f"short:{RUN}")
        return ("▶️ The result line." + "\n\n🗓 the episode's card", [[control.HOME]])
    bot._process_update(_tap(dash, f"shnot:{db.run_key(RUN)}:tok"), send)
    assert fake.messages[dash]["text"].startswith("📋 Queue")
    item = notifications.open_item(db, f"short:{RUN}")
    assert "The result line." in item["body"] and "the episode's card" not in item["body"]
    assert item["section"] == ("info" if posted else "needs")
    verbs = [a["callback_data"].partition(":")[0] for a in item["actions"]]
    assert verbs == (["cpost"] if posted else ["shfind", "cpost"])
    assert posting_view.short_cut_off(db) == []          # answered: nothing is owed


@pytest.mark.usefixtures("short")
def test_a_send_that_raises_after_another_screen_opened_is_a_notice_too(db, monkeypatch):
    from src import notifications
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)

    def send(action, args):
        _elsewhere(bot, dash)
        raise RuntimeError("the line dropped")
    bot._process_update(_tap(dash, f"shnot:{db.run_key(RUN)}:tok"), send)
    assert fake.messages[dash]["text"].startswith("📋 Queue")
    assert "did not work" in notifications.open_item(db, f"short:{RUN}")["body"]


@pytest.mark.usefixtures("short")
def test_a_restart_while_sending_says_once_what_posting_knows(db, monkeypatch):
    from src import notifications
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)
    notifications.resolve(db, f"short:{RUN}")
    posting_view.short_owed(db, RUN, "tap1", True)
    posting_view.short_owed(db, RUN, "tap2", True)
    posting_view.short_owed(db, RUN, "tap2", False)       # a second tap, refused: the first is still owed
    bot._say_cut_off_shorts()                             # its process lives: the answer is still to come
    assert notifications.open_item(db, f"short:{RUN}") is None
    dead = dict(publisher.short_sender(), pid_started="another process")
    db.set_setting(posting_view.SHORT_CARD_PREFIX + RUN + "|tap1", json.dumps(dead))
    bot._say_cut_off_shorts()
    item = notifications.open_item(db, f"short:{RUN}")
    assert item["section"] == "needs" and "Posting says: <b>not found yet: check YouTube</b>" in item["body"]
    assert [a["callback_data"].partition(":")[0] for a in item["actions"]] == ["shfind", "cpost"]
    notifications.resolve(db, f"short:{RUN}")
    bot._say_cut_off_shorts()
    assert notifications.open_item(db, f"short:{RUN}") is None
