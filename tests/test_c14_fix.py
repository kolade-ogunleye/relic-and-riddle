"""cand14 integration review fixes (S1-S6, N1-N5): gaps between the TikTok cross-post (QF-152), the Facebook text post
and photo card (QF-151) and Telegram G2/G9 posting consent, each driven through the bot's own dispatch where a tap is
involved. Every request is stubbed; nothing reaches a network."""
import html
import json
import re
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
import requests

from src import config, control, posting_view, publishable
from tests import test_qf73_topic_bank as qf73
from tests import test_qf152_tiktok as qf152
from tests import test_tg_g2_posting_consent as g2
from tests.test_qf152_tiktok import RUN, SLOT, _booked_tiktok
from tests.test_ui01b_dashboard_in_place import make_bot

review, tiktok_on, desk = qf152.review, qf152.tiktok_on, g2.desk   # their fixtures, used by name below
_IDS = iter(range(1, 100_000))


def _dispatch(db, c, monkeypatch, **actions):
    """The bot on an offline Telegram, the real command handler with the coordinator's own posting methods."""
    bot, wire = make_bot(db, monkeypatch)
    names = {"cancelpost": "cancel_post", "retryreel": "retry_reel", "rebook": "rebook_followers",
             "pubok": "confirm_posted", "pubno": "confirm_not_posted", "retrypost": "retry_post",
             "carspace": "post_carousel_anyway"}
    run_actions = {n: getattr(c, m) for n, m in names.items()}
    run_actions.update(actions)
    handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions=run_actions)
    wire.messages[42] = {"text": "a card"}

    def tap(data):
        before = len(wire.calls)
        bot._process_update({"callback_query": {"id": f"q{next(_IDS)}", "data": data, "from": {"id": 7},
                                                "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
        return wire.calls[before:]
    return SimpleNamespace(bot=bot, wire=wire, tap=tap, handle=handle)


def _said(calls) -> str:
    return "\n".join(str(d.get("text") or d.get("caption") or "") for _, d in calls)


def _buttons(calls) -> list[dict]:
    out = []
    for _, d in calls:
        markup = d.get("reply_markup")
        rows = (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", [])
        out += [b for row in rows for b in row]
    return out


def _data(calls, prefix) -> str:
    found = [b["callback_data"] for b in _buttons(calls) if b.get("callback_data", "").startswith(prefix)]
    assert found, f"no {prefix} button in {_said(calls)}"
    return found[0]


def _tiktoks(db, *statuses):
    return [p for p in db.list_scheduled_posts(statuses, run_id=RUN) if p["kind"] == "tiktok"]


# ------------------------------------------------------------------ S1: Cancel Reel, then the run posted again
def test_s1_cancel_reel_then_post_again_books_the_approved_tiktok_again(review, monkeypatch, tiktok_on):
    db, run_dir = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    db.update_run(RUN, "scheduled")
    reel = db.add_scheduled_post(RUN, "reel", SLOT.astimezone(UTC).isoformat(), [])
    desk = _dispatch(db, c, monkeypatch)
    asked = desk.tap(f"cancelask:{reel}")
    assert "TikTok" in _said(asked)
    desk.tap(_data(asked, "cancelpost:"))                               # ✅ Yes, cancel it
    tik = _tiktoks(db, "cancelled")
    assert [p["detail"] for p in tik] == [{"reason": "cancelled with its Reel"}]
    reel_row = next(p for p in db.list_scheduled_posts(("cancelled",), run_id=RUN) if p["kind"] == "reel")
    assert reel_row["detail"] == {"reason": "cancelled by the operator"}
    text, _ = posting_view.posting_episode(db, RUN)
    assert "you cancelled its Reel" in text
    # Post for real books its followers again (main.promote_run / schedule_run -> _book_followers): the TikTok too
    lines = c._book_followers(RUN, run_dir, SLOT + timedelta(days=1))
    assert any(x.startswith("🎵 TikTok: ") and "not booked" not in x for x in lines), lines
    assert len(_tiktoks(db, "pending")) == 1
    assert c._book_tiktok(db.get_run(RUN), SLOT + timedelta(days=1)) == []   # booked once, never twice
    assert len(_tiktoks(db, "pending")) == 1


def test_s1_a_tiktok_you_cancelled_alone_stays_cancelled_and_the_receipt_says_so(review, monkeypatch, tiktok_on):
    db, run_dir = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    desk = _dispatch(db, c, monkeypatch)
    asked = desk.tap(f"cancelask:{posts[0]['id']}")
    assert "Only this TikTok booking is cancelled" in _said(asked)
    desk.tap(_data(asked, "cancelpost:"))
    assert _tiktoks(db, "cancelled")[0]["detail"] == {"reason": "cancelled by the operator"}
    lines = c._book_followers(RUN, run_dir, SLOT + timedelta(days=1))
    assert "🎵 TikTok: not booked (you cancelled it)" in lines and not _tiktoks(db, "pending")


# ------------------------------------------------------------------ S2: G2's confirmations name the TikTok they book
def _tiktok_run(desk, monkeypatch, tiktok=True, status="publish_unknown"):
    """An unknown Reel upload (G2's fixture) whose run would book a TikTok with its followers; only the vendor, the
    release checks and the card's TikTok text are stubbed: _book_followers and _book_tiktok run for real."""
    import main
    from src import publisher as pub
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    monkeypatch.setattr(config, "TIKTOK_POSTS", tiktok)
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "SELF_ONLY")
    monkeypatch.setattr(config, "TIKTOK_OFFSET_MINUTES", 120)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    monkeypatch.setattr(pub.UploadPostPublisher, "configured", lambda self: True)
    monkeypatch.setattr(pub.InstagramGraphPublisher, "configured", lambda self: False)
    monkeypatch.setattr(pub.FacebookPageReelsPublisher, "configured", lambda self: False)
    monkeypatch.setattr(desk.co, "_require_release", lambda *a, **k: None)
    monkeypatch.setattr(desk.co, "_facebook_finishing", lambda run_id: None)
    monkeypatch.setattr(desk.co, "_ledger_platforms", lambda: ["facebook", "instagram"], raising=False)
    monkeypatch.setattr(publishable, "tiktok_caption", lambda db, run_id, meta: "ok")
    monkeypatch.setattr(publishable, "tiktok_card_privacy", lambda db, run_id: "SELF_ONLY")
    run_id, topic, reel, follower = g2._unknown_upload(desk)
    desk.db.update_run(run_id, status, script_payload={
        "title": "T", "topic_id": topic, "hashtags": ["#Place"],
        "caption": "A long enough caption line about the place here.\n\nWould you go there one day?\n#Place"})
    if status == "published":   # the Reel posted after all (a retry): its booking says so
        desk.db.update_scheduled_post(reel, "published", detail={"posted_at": "2026-12-05T18:01:00+00:00"})
    tik = desk.db.add_scheduled_post(run_id, "tiktok", "2026-12-05T20:00:00+00:00", [])
    desk.db.update_scheduled_post(tik, "cancelled", detail={"reason": "the Reel did not post"})
    return run_id, desk.db.run_key(run_id)


def _pending_tiktoks(db, run_id):
    return [p for p in db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "tiktok"]


def test_s2_retry_reel_names_the_tiktok_yes_books_and_tiktok_posts_is_bound(desk, monkeypatch):
    run_id, key = _tiktok_run(desk, monkeypatch)
    desk.tap(f"pubno:{key}")
    asked = desk.tap(f"retryreelask:{key}")
    assert "its carousel and TikTok are booked again after it" in g2._said(asked)
    yes = g2._yes_in(asked, "retryreel")
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)                   # changed between the question and Yes
    again = desk.tap(yes)
    assert desk.co.publisher.calls == [] and "Nothing was done" in g2._said(again)
    assert "its carousel is booked again" in g2._said(again)   # the fresh question, as it is now
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    asked = desk.tap(f"retryreelask:{key}")
    done = desk.tap(g2._yes_in(asked, "retryreel"))
    assert desk.co.publisher.calls == [("reel", ["facebook", "instagram"], False)]
    assert "🎵 TikTok: " in g2._said(done) and len(_pending_tiktoks(desk.db, run_id)) == 1


def test_s2_retry_reel_without_tiktok_posts_names_no_tiktok_and_books_none(desk, monkeypatch):
    run_id, key = _tiktok_run(desk, monkeypatch, tiktok=False)
    desk.tap(f"pubno:{key}")
    asked = desk.tap(f"retryreelask:{key}")
    assert "TikTok" not in g2._said(asked)
    desk.tap(g2._yes_in(asked, "retryreel"))
    assert not _pending_tiktoks(desk.db, run_id)


def test_s2_book_again_names_the_tiktok_and_its_time_and_the_episode_line_too(desk, monkeypatch):
    run_id, key = _tiktok_run(desk, monkeypatch, status="published")
    text, _ = posting_view.posting_episode(desk.db, run_id)
    assert "Carousel and TikTok: " in text
    asked = desk.tap(f"rebookask:{key}")
    said = g2._said(asked)
    assert "Book carousel and TikTok again?" in said and "Its TikTok is booked for " in said
    desk.tap(g2._yes_in(asked, "rebook"))
    assert len(_pending_tiktoks(desk.db, run_id)) == 1
    # a TikTok you cancelled alone is never named, nor booked
    tik = _pending_tiktoks(desk.db, run_id)[0]
    desk.db.update_scheduled_post(tik["id"], "cancelled", detail={"reason": "cancelled by the operator"})
    for p in desk.db.list_scheduled_posts(("pending", "waiting"), run_id=run_id):
        desk.db.update_scheduled_post(p["id"], "cancelled", detail={"reason": "the Reel did not post"})
    assert "TikTok" not in g2._said(desk.tap(f"rebookask:{key}"))


# ------------------------------------------------------------------ S3: the text post and photo card are sent once
class Wire:
    """requests.post stand-in for Upload-Post: raises the given errors in turn, then answers `answer`; counts POSTs."""

    def __init__(self, errors=(), answer=None):
        self.errors, self.calls = list(errors), []
        self.answer = answer or (200, {"success": True, "results": {
            "facebook": {"success": True, "post_url": "https://facebook.example/post/1"}}})

    def __call__(self, url, **kw):
        self.calls.append(url)
        if self.errors:
            raise self.errors.pop(0)
        status, body = self.answer
        if body is None:   # a gateway page: no JSON at all
            return SimpleNamespace(status_code=status, json=lambda: json.loads("<html>"), text="<html>gateway</html>")
        return SimpleNamespace(status_code=status, json=lambda: body, text=json.dumps(body))


def _never_made():
    return requests.ConnectionError("HTTPSConnectionPool: Max retries exceeded (Caused by NewConnectionError('Failed "
                                    "to establish a new connection'))")


def _aborted():
    return requests.ConnectionError("('Connection aborted.', RemoteDisconnected('Remote end closed connection'))")


# (name, errors, answer, POSTs made, booking status)
SEND_ONCE = [
    ("read timeout", [requests.ReadTimeout("read timed out")], None, 1, "unknown"),
    ("aborted after the send", [_aborted()], None, 1, "unknown"),
    ("reset after the send", [requests.ConnectionError("ConnectionResetError(10054)")], None, 1, "unknown"),
    ("never connected twice", [_never_made(), _never_made()], None, 2, "failed"),
    ("never connected, then posted", [_never_made()], None, 2, "published"),
    ("server error", [], (502, {"message": "bad gateway"}), 1, "unknown"),
    ("an answer that does not say", [], (200, None), 1, "unknown"),
    ("an explicit rejection", [], (400, {"success": False, "message": "the Page refused the post"}), 1, "failed"),
]


def send_once_params():
    return pytest.mark.parametrize("name, errors, answer, posts, status", SEND_ONCE, ids=[s[0] for s in SEND_ONCE])


# ------------------------------------------------------------------ S4: a lasting "Did it post?" for unknown bookings
def dismissed_notice(db, post_id):
    """The booking's one-off unknown notice (post-failed:<id>), posted and then dismissed by the operator."""
    from src import notifications as notes
    item = notes.post(db, notes.NEEDS, f"post-failed:{post_id}", "Not sure it posted", "check it")
    item_id = item if isinstance(item, int) else notes.open_item(db, f"post-failed:{post_id}")["id"]
    notes.close(db, item_id, notes.DISMISSED)
    assert not notes.has_open(db, f"post-failed:{post_id}")


def question_item(db, post_id):
    from src import notice_conditions
    from src import notifications as notes
    notice_conditions.sync(db)
    return notes.open_item(db, notice_conditions.PREFIX + notice_conditions.UNKNOWN_BOOKING + str(post_id))


def test_s4_an_unknown_tiktok_keeps_its_question_until_answered_once(review, monkeypatch, tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    pid = posts[0]["id"]
    db.update_scheduled_post(pid, "unknown", detail={"error": "timeout"})
    from src import notifications as notes
    notes.post(db, notes.NEEDS, f"post-failed:{pid}", "Not sure the TikTok posted", "check it")
    assert question_item(db, pid) is None                          # its own notice asks while it is open
    dismissed_notice(db, pid)
    item = question_item(db, pid)
    actions = [a["callback_data"] for a in json.loads(item["actions"])] if isinstance(item["actions"], str) else [
        a["callback_data"] for a in item["actions"]]
    assert actions[:2] == [f"ttok:{pid}", f"ttno:{pid}"] and "Check TikTok" in item["body"]
    assert all(len(a.encode()) <= 64 for a in actions)
    desk = _dispatch(db, c, monkeypatch)
    said = _said(desk.tap(f"ttno:{pid}"))
    assert "did not post" in said and _tiktoks(db, "failed")[0]["id"] == pid
    assert question_item(db, pid) is None                          # settled: the item resolved itself
    assert "Nothing changed" in _said(desk.tap(f"ttok:{pid}"))      # the other old button: nothing changes
    assert _tiktoks(db, "failed")[0]["id"] == pid


@pytest.mark.parametrize("kind, where, answers", [
    ("fb_text", "Check the Facebook Page", ["fbtok:", "fbtno:", "fbt:"]),
    ("fb_photo", "Check the Facebook Page", ["fbpok:", "fbpno:", "fbp:"]),
    ("tiktok", "Check TikTok", ["ttok:", "ttno:"]),
])
def test_n1_a_recovered_claim_names_its_own_platform_and_carries_its_answer(review, monkeypatch, kind, where, answers):
    """N1: a booking left "posting" by a process that died is settled unknown with its kind's own words and buttons
    (the text post and photo card said "Facebook and Instagram"; neither notice carried its It posted / It didn't)."""
    db, _ = review
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)   # the item's fields reach the sender
    c = qf152._coordinator(db)
    got = []
    c._alert = lambda text, **k: got.append((text, k))
    pid = db.add_scheduled_post(RUN, kind, SLOT.astimezone(UTC).isoformat(), [])
    db.update_scheduled_post(pid, "posting", detail={"claim": {"at": "x"}})
    c._recover_photo_claims()
    assert next(p for p in db.list_scheduled_posts(("unknown",)) if p["id"] == pid)
    text, item = got[0]
    assert where in text and "Instagram" not in text
    data = [b["callback_data"] for row in item.get("buttons") or [] for b in row] + [
        a["callback_data"] for a in item.get("actions") or []]
    assert all(any(d == f"{a}{pid}" for d in data) for a in answers), data
    assert all(len(d.encode()) <= 64 for d in data)


# ------------------------------------------------------------------ S5: one non-Reel feed post a day, carousels too
sensitive_db, carousel_week, frozen = qf73.sensitive_db, qf73.carousel_week, qf73.frozen   # QF-73's fixtures


def _feed_post_thursday(db, run_id="r2", kind="fb_text", status="published"):
    """A text post (or photo card) that went out (`status` pending: is booked) on Thursday 9 May 2030, two hours before
    the slot r0's carousel takes: too close to share the day (rc100: from Tuesday to Thursday they may, four hours
    apart)."""
    from src import post_schedule
    at = post_schedule.carousel_time(qf73.datetime(2030, 5, 9).date()) - timedelta(hours=2)
    return db.add_scheduled_post(run_id, kind, at.astimezone(UTC).isoformat(), [], status=status)


def _alerts(coord):
    coord.alerts = []
    coord._alert = lambda text, buttons=None, group=None, **k: coord.alerts.append(text)


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
def test_s5_a_day_holding_a_text_post_or_photo_card_takes_no_carousel_and_says_so(carousel_week, kind):
    db = carousel_week.db
    _feed_post_thursday(db, kind=kind)
    _alerts(carousel_week)
    carousel_week.week(9)
    assert carousel_week.posted == []                              # Thursday was its only slot; it does not take it
    said = [a for a in carousel_week.alerts if "Carousel waits" in a]
    assert len(said) == 1 and ("text post" if kind == "fb_text" else "photo card") in said[0]
    assert "one non-Reel feed post a day" in said[0] and "won't post" in said[0]
    from src import posting_view
    assert not posting_view.carousel_outlook(db, carousel_week.monday)["plan"]   # Posting never promises Thursday


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
def test_s5_a_text_post_or_photo_card_only_booked_gives_way_to_the_carousel(carousel_week, kind):
    """rc100: a daily post never moves a carousel."""
    _feed_post_thursday(carousel_week.db, kind=kind, status="pending")
    _alerts(carousel_week)
    carousel_week.week(9)
    assert carousel_week.posted == [("r0", "Thu")] and not any("Carousel waits" in a for a in carousel_week.alerts)


def test_s5_post_anyway_sets_the_feed_day_aside_for_that_carousel(carousel_week):
    db = carousel_week.db
    _feed_post_thursday(db)
    car = qf73._carousel(db, "r0")
    db.update_scheduled_post(car["id"], "waiting", detail={**(car.get("detail") or {}), "post_anyway": True,
                                                           "priority": True})
    carousel_week.week(9)
    assert carousel_week.posted == [("r0", "Thu")]


def test_s5_a_carousels_facebook_retry_waits_for_a_day_without_a_feed_post(review, monkeypatch):
    db, _ = review
    c = qf152._coordinator(db)
    desk = _dispatch(db, c, monkeypatch)
    from datetime import datetime

    from src import fb_text_post, post_schedule
    monkeypatch.setattr(fb_text_post, "GRID_DAYS", ())   # whatever weekday this runs on
    today = datetime.now(UTC).astimezone(post_schedule.tz()).replace(hour=9, minute=0, second=0, microsecond=0)
    car = db.add_scheduled_post(RUN, "carousel", None, [], status="waiting")
    db.update_scheduled_post(car, "failed", detail={"failed": {"facebook": "timeout"}, "ok": {"instagram": "u"}})
    db.add_scheduled_post(RUN, "fb_text", today.astimezone(UTC).isoformat(), [], status="published")
    asked = _said(desk.tap(f"retrypostask:{car}"))
    assert "not offered" in asked and "one non-Reel feed post a day" in asked
    sent = []
    monkeypatch.setattr(c.publisher, "publish_photos", lambda *a, **k: sent.append(a) or {"status": "published"})
    said = c.retry_post(car)
    assert sent == [] and "Not retried" in said and "text post" in said


# ------------------------------------------------------------------ S6: It didn't post / Back to queue say what stays
def test_s6_it_didnt_post_and_back_to_queue_say_the_text_post_and_photo_card_stay_with_their_cancel(desk):
    run_id, topic, reel, follower = g2._unknown_upload(desk)
    db = desk.db
    text_post = db.add_scheduled_post(run_id, "fb_text", "2026-12-09T14:00:00+00:00", [])
    card = db.add_scheduled_post(run_id, "fb_photo", "2026-12-12T17:00:00+00:00", [])
    key = db.run_key(run_id)
    said = desk.tap(f"pubno:{key}")
    for words in ("Its Facebook text post", "Its Facebook photo card", "stays booked"):
        assert words in g2._said(said)
    cancels = [b["callback_data"] for b in _buttons(said) if b["text"].startswith("⏹ Cancel")]
    assert cancels == [f"cancelask:{text_post}", f"cancelask:{card}"]
    asked = desk.tap(f"npqueueask:{key}")
    assert "Its Facebook text post" in g2._said(asked) and "Its Facebook photo card" in g2._said(asked)
    assert [b["callback_data"] for b in _buttons(asked) if b["text"].startswith("⏹ Cancel")] == cancels
    done = desk.tap(g2._yes_in(asked, "npqueue"))
    assert "stays booked" in g2._said(done) and db.not_posted_choice(run_id) == "requeued"
    assert {p["id"] for p in db.list_scheduled_posts(("pending",), run_id=run_id)} == {text_post, card}


# ------------------------------------------------------------------ nits N2-N5
def _recorded(monkeypatch, db):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)   # the item's fields reach the sender
    c = qf152._coordinator(db)
    c.got = []
    c._alert = lambda text, **k: c.got.append((text, k))
    return c


@pytest.mark.parametrize("kind, name", [("fb_text", "Facebook text post"), ("fb_photo", "Facebook photo card")])
def test_n2_a_held_text_post_or_photo_card_is_named_and_grouped_by_its_run(review, monkeypatch, kind, name):
    db, _ = review
    c = _recorded(monkeypatch, db)
    pid = db.add_scheduled_post(RUN, kind, SLOT.astimezone(UTC).isoformat(), [])
    post = next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == pid)
    c._hold_booking(post, RuntimeError("the database is locked"))
    text, item = c.got[0]
    assert f"{name} not posted yet" in text and kind not in text and item["run"] == RUN


def test_n3_a_held_bookings_item_closes_once_it_posts_and_stays_while_it_is_held(review, monkeypatch, tiktok_on):
    from src import notifications as notes
    db, _ = review
    c = _recorded(monkeypatch, db)
    c._recover_photo_claims = lambda: None
    c._post_carousel_if_due = lambda now: None
    held = db.add_scheduled_post(RUN, "tiktok", SLOT.astimezone(UTC).isoformat(), [])
    other = db.add_scheduled_post(RUN, "tiktok", SLOT.astimezone(UTC).isoformat(), [])
    for pid in (held, other):
        notes.post(db, notes.NEEDS, f"post-held:{pid}", "TikTok not posted yet", "the vendor's daily limit")

    def one_pass(post, now):   # the vendor takes the first; the second is still held by its limit
        if post["id"] == held:
            db.update_scheduled_post(held, "published")
    monkeypatch.setattr(c, "_post_one_due", one_pass)
    c._post_due(SLOT.astimezone(UTC) + timedelta(hours=2))
    assert not notes.has_open(db, f"post-held:{held}") and notes.has_open(db, f"post-held:{other}")


def test_n4_the_photo_card_screen_cuts_its_caption_between_tags_never_inside_one(monkeypatch, tmp_path):
    from src import fb_photo_card as pc
    from src.telegram_pages import shown_len
    card = tmp_path / "card.jpg"
    card.write_bytes(b"jpg")
    long = "<b>Head</b>\n" + "<i>" + "word &amp; " * 200 + "</i>"
    monkeypatch.setattr(pc, "card", lambda db, post, photo=False: (long, []))
    sent = []
    assert pc.screen(None, {"id": 1, "detail": {"card": str(card), "text": "t"}},
                     lambda path, caption, rows: sent.append(caption) or True, [])
    caption = sent[0]
    assert shown_len(caption) <= pc.CAPTION_LIMIT and caption.endswith("…</i>") and "&amp" in caption
    assert not caption.rstrip("…</i>").endswith("&am")


# ------------------------------------------------------------------ round 2 M2: a run key is never read as a booking id
def test_m2_back_to_queue_names_only_its_own_runs_posts_when_its_key_is_another_runs_booking_id(desk):
    db = desk.db
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_a", topic)                                   # an older run, rowid 1
    others = [db.add_scheduled_post("run_a", "fb_text", f"2026-12-0{d}T14:00:00+00:00", []) for d in (8, 9)]
    run_id, _, _, _ = g2._unknown_upload(desk)                      # run_u1
    key = db.run_key(run_id)
    clash = [p["id"] for p in db.list_scheduled_posts(("pending",), run_id="run_a") if str(p["id"]) == str(key)]
    assert clash, "the run's key must equal one of run_a's booking ids for this test to bite"
    own = db.add_scheduled_post(run_id, "fb_photo", "2026-12-12T17:00:00+00:00", [])
    desk.tap(f"pubno:{key}")
    asked = desk.tap(f"npqueueask:{key}")
    said, data = g2._said(asked), [b["callback_data"] for b in _buttons(asked)]
    assert html.escape(db.run_label(run_id)) in said and html.escape(db.run_label("run_a")) not in said
    assert "Its Facebook photo card" in said and "Its Facebook text post" not in said
    assert f"cancelask:{own}" in data and not any(f"cancelask:{o}" in data for o in others)
    assert f"cpost:{key}" in data and f"cpost:{db.run_key('run_a')}" not in data
    done = desk.tap(g2._yes_in(asked, "npqueue"))
    assert db.not_posted_choice(run_id) == "requeued" and "Its Facebook text post" not in g2._said(done)
    assert {p["id"] for p in db.list_scheduled_posts(("pending",), run_id="run_a")} == set(others)


# ------------------------------------------------------------------ round 2 S-1: Post anyway names the day's feed posts
def test_s_1_post_anyway_names_the_days_feed_post_and_a_feed_post_booked_since_refuses_yes(carousel_week, frozen,
                                                                                           monkeypatch, tmp_path):
    """QF-73b's scenario: r2 loses Thursday 9 May to r5, whose deadline is the earlier (rc86: its Reel posted half an
    hour before r2's; r5 was a newer episode, which went first), and is offered Post anyway, which takes Thursday.
    A photo card booked for that Thursday between the question and Yes refuses Yes; the fresh question names it."""
    from src import post_schedule
    db, monday = carousel_week.db, carousel_week.monday
    db.update_scheduled_post(qf73._carousel(db, "r0")["id"], "cancelled")
    tuesday = post_schedule.reel_time((monday + timedelta(days=1)).date()) + timedelta(minutes=1)
    qf73._another(db, tmp_path, "r5", "2", monday - timedelta(minutes=30))
    _alerts(carousel_week)
    qf73._passes(carousel_week, frozen, tuesday, 2)
    car = qf73._carousel(db, "r2")["id"]
    desk = _dispatch(db, carousel_week, monkeypatch)
    asked = desk.tap(f"carspaceask:{car}")
    assert "Post anyway?" in _said(asked) and "Thu 09 May" in _said(asked)
    assert "That day also has" not in _said(asked)
    _feed_post_thursday(db, kind="fb_photo", status="pending")        # booked between the question and Yes
    again = desk.tap(_data(asked, f"carspace:{car}:"))
    said = _said(again)
    assert "Nothing was done" in said and not (qf73._carousel(db, "r2").get("detail") or {}).get("post_anyway")
    assert "Its Facebook post takes the place of the photo card of" in said
    # the slot is two hours before the carousel's (10:00 or 17:00) in the audience's zone; in another operator zone
    # (production's America/Edmonton) the operator's time comes first and the slot follows in brackets
    assert re.search(r"at (?:1[07]:00 [A-Z]{2,5}|\d\d:\d\d [A-Z]{2,5} \(1[07]:00 [A-Z]{2,5}\))\.", said)
    final = desk.tap(_data(again, f"carspace:{car}:"))                # Yes on the question as it is now
    assert "Thu 09 May" in _said(final) and (qf73._carousel(db, "r2").get("detail") or {}).get("post_anyway")
    qf73._passes(carousel_week, frozen, tuesday + timedelta(hours=2), 3 * 24, every=60)
    assert ("r2", "Thu") in carousel_week.posted                     # your override: it posts beside the card
