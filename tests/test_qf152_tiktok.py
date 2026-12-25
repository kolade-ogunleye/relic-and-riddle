"""QF-152 v1: the approved Reel cross-posted to TikTok with its own caption and the AI label.

The settings (off by default, a private SELF_ONLY privacy level, the Reel's slot + 2 h, each validated), the review card
listing the TikTok caption word for word (so the Reel's Approve covers it, and only it), the bait and duplicate checks
on it, the booking at the Reel's slot + offset (moved with the Reel, cancelled with it, cancellable alone, replay-safe,
never posted when the Reel did not post), the Upload-Post request (TikTok's fields, is_aigc from the Reel's own AI-label
assessment, an idempotency key per run, booking and text), the dry run (recorded, nothing sent), the vendor's limits,
the receipts and the content ledger. Every request is stubbed; nothing reaches a network.
"""
import html
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import main
from src import ai_label, config, content_ledger, control, post_schedule, posting_view, publishable, publisher
from src.db import PipelineDatabase
from src.publisher import MetaPublisher, UploadPostPublisher
from src.telegram_bot import TelegramApprovalBot
from src.telegram_state import initialize, put, review_fingerprint

TOPIC = {"id": "stone_city", "title": "The Stone City", "sub_theme": "Lost Cities", "hook": "h",
         "location": {"name": "Stone City", "city": "Rockford", "country": "Narnia"},
         "hashtags": ["#StoneCity", "#AncientMysteries", "#Archaeology"]}
CAPTION = ("A city carved into one hill 🏛️\nIts builders left no name, and no one knows why they left.\n\n"
           "Would you go down into the lowest level?\n#StoneCity #Archaeology")
PAYLOAD = {"topic_id": "stone_city", "title": "The City Inside the Hill", "caption": CAPTION,
           "first_comment": "Which level would you explore first?", "hashtags": ["#StoneCity", "#Archaeology"]}
RUN = "run_stone"
SLOT = datetime(2026, 12, 8, 12, 0, tzinfo=post_schedule.tz())   # the Reel's slot (a Tuesday, 12:00 audience time)


@pytest.fixture
def tiktok_on(monkeypatch):
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "SELF_ONLY")
    monkeypatch.setattr(config, "TIKTOK_OFFSET_MINUTES", 120)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)


@pytest.fixture
def review(tmp_path):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [TOPIC]}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)
    initialize(db)
    run_dir = tmp_path / RUN
    run_dir.mkdir()
    (run_dir / "master.mp4").write_bytes(b"offline review video")
    Image.new("RGB", (20, 20)).save(run_dir / "thumbnail_cover.jpg")
    db.create_run(RUN, "stone_city")
    db.update_run(RUN, "pending_approval", script_payload=PAYLOAD, master_video_path=run_dir / "master.mp4",
                  thumbnail_cover_path=run_dir / "thumbnail_cover.jpg",
                  thumbnail_grid_path=run_dir / "thumbnail_cover.jpg")
    db.record_approval(RUN, "stone_city", None)
    put(db, "review-media", RUN, review_fingerprint(db, RUN))
    return db, run_dir


def _send_card(db, monkeypatch):
    """The review card as the bot sends it (its record is what Approve may post); returns its text."""
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    calls = []
    monkeypatch.setattr(bot, "_api",
                        lambda method, **kw: calls.append((method, kw.get("data", {}))) or {"message_id": 300})
    bot.send_review_card(RUN, PAYLOAD)
    return "\n".join(d.get("text", "") for m, d in calls if m == "sendMessage")


def _tiktok_text(db):
    meta = publishable.envelope_metadata(PAYLOAD, TOPIC)
    return publisher.tiktok_fields(meta)["caption"]


class Sent:
    """requests.post stand-in for Upload-Post: records each request, answers published with a TikTok link."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, headers=None, data=None, files=None, timeout=None, **kw):
        self.calls.append({"url": url, "headers": headers, "data": list(data or []), "files": files})
        return SimpleNamespace(status_code=200, json=lambda: {"success": True, "results": {
            "tiktok": {"success": True, "url": "https://tiktok.example/@acct/video/1"}}})


def _coordinator(db, sent=None):
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, False
    c.notices = []
    c._alert = lambda text, **k: c.notices.append(text)
    c.publisher = MetaPublisher(db, publishers=[UploadPostPublisher(api_key="k", user="u")])
    return c


def _published_reel(db):
    """The Reel posted at its slot (the run published, its booking published)."""
    db.update_run(RUN, "published")
    return db.add_scheduled_post(RUN, "reel", SLOT.astimezone(UTC).isoformat(), [], status="published")


def _booked_tiktok(db, monkeypatch, c=None):
    _send_card(db, monkeypatch)
    c = c or _coordinator(db)
    lines = c._book_tiktok(db.get_run(RUN), SLOT)
    posts = [p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok"]
    return c, lines, posts


# ------------------------------------------------------------------ settings
def test_settings_are_off_and_private_by_default_and_refuse_bad_values():
    assert config.tiktok_settings() == (False, "SELF_ONLY", 120)
    assert config.tiktok_settings(None, None, None, ["12:00", "19:00"]) == (False, "SELF_ONLY", 120)
    assert config.tiktok_settings("true", "public_to_everyone", "240") == (True, "PUBLIC_TO_EVERYONE", 240)
    for args, said in ((("false", "PUBLIC", "120"), "TIKTOK_PRIVACY_LEVEL"),
                       (("false", "SELF_ONLY", "0"), "whole number"),
                       (("false", "SELF_ONLY", "1.5"), "whole number"),
                       (("false", "SELF_ONLY", "300"), "next day"),          # 19:00 + 5 h is midnight
                       (("false", "SELF_ONLY", "120", ["12:00", "22:30"]), "next day")):
        with pytest.raises(ValueError, match=said):
            config.tiktok_settings(*args)
    source = Path(config.__file__).read_text(encoding="utf-8")   # read where every setting is read
    for name in ("TIKTOK_POSTS", "TIKTOK_PRIVACY_LEVEL", "TIKTOK_OFFSET_MINUTES"):
        assert f'os.getenv("{name}"' in source


def test_the_tiktok_slot_is_the_reels_plus_the_offset_on_the_reels_day(tiktok_on):
    assert post_schedule.tiktok_time(SLOT) == SLOT + timedelta(hours=2)
    late = datetime(2026, 12, 9, 19, 0, tzinfo=post_schedule.tz())
    assert post_schedule.follower_time("tiktok", late).date() == late.date()
    assert set(post_schedule.TIMED_FOLLOWERS) == {"tiktok"}   # Story pictures are retired (2026-12-24)


# ------------------------------------------------------------------ the review card
def test_the_card_lists_the_tiktok_caption_word_for_word_only_while_tiktok_posts(review, monkeypatch, tiktok_on):
    db, _ = review
    text = _send_card(db, monkeypatch)
    tiktok = _tiktok_text(db)
    record = publishable.load_record(db, RUN)
    assert record["copy"]["tiktok.caption"] == tiktok and record["tiktok"]["privacy_level"] == "SELF_ONLY"
    # its own text (the question first), different from every other platform's
    assert tiktok.startswith("Would you go down into the lowest level?")
    assert tiktok not in (record["copy"]["reel.caption"], record["copy"]["reel.facebook_caption"],
                          record["copy"]["short.description"])
    one_line = html.escape(tiktok).replace("\n", " ⏎ ")
    assert f"caption word for word: {one_line}" in text
    assert re.search(r"TikTok, 2 h after the Reel once it has posted \(private, only the account sees it; AI label "
                     r"(on|off)\)", text)
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    text = _send_card(db, monkeypatch)
    assert "tiktok.caption" not in publishable.load_record(db, RUN)["copy"] and "TikTok" not in text


def test_bait_and_a_duplicate_tiktok_caption_hold_the_post_only_while_tiktok_posts(tiktok_on, monkeypatch):
    meta = publishable.envelope_metadata(PAYLOAD, TOPIC)
    copy = publishable.card_copy(meta, tiktok=True)
    assert publishable.post_problems(copy) == []
    baited = dict(copy, **{"tiktok.caption": copy["tiktok.caption"] + "\nFollow us for more lost cities!"})
    held = publishable.post_problems(baited)
    assert len(held) == 1 and "tiktok.caption still has engagement bait" in held[0]
    same = dict(copy, **{"tiktok.caption": copy["reel.caption"]})
    assert any("Instagram and TikTok would receive the same Reel caption" in h for h in publishable.post_problems(same))
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)        # not posted: not compared
    assert publishable.post_problems(baited) == publishable.post_problems(same) == []


def test_a_card_made_while_tiktok_was_off_covers_no_tiktok(review, monkeypatch, tiktok_on):
    db, _ = review
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    _send_card(db, monkeypatch)
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    lines = _coordinator(db)._book_tiktok(db.get_run(RUN), SLOT)
    assert lines and "not booked" in lines[0] and "did not list the TikTok caption" in lines[0]
    assert not [p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok"]


# ------------------------------------------------------------------ booking, moving, cancelling
def test_approve_books_the_tiktok_two_hours_after_the_reel_once_with_its_ledger_rows(review, monkeypatch, tiktok_on):
    db, _ = review
    c, lines, posts = _booked_tiktok(db, monkeypatch)
    assert len(posts) == 1 and lines == [f"🎵 TikTok: {post_schedule.fmt(SLOT + timedelta(hours=2))} "
                                         "(private, only the account sees it)"]
    assert datetime.fromisoformat(posts[0]["due_at"]) == SLOT + timedelta(hours=2)
    rows = [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]
    assert len(rows) == 1 and rows[0]["state"] == "booked" and rows[0]["booking_id"] == posts[0]["id"]
    assert rows[0]["detail"]["text"] == content_ledger.normalize_caption(_tiktok_text(db))
    assert c._book_tiktok(db.get_run(RUN), SLOT) == []        # booked once: a rebook or retry never adds another
    assert len([p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok"]) == 1
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    db.update_scheduled_post(posts[0]["id"], "cancelled")
    assert c._book_tiktok(db.get_run(RUN), SLOT) == []        # off: nothing booked, nothing said


def test_the_tiktok_moves_with_its_reel_and_is_cancelled_with_it(review, monkeypatch, tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    db.update_run(RUN, "scheduled")
    reel = db.add_scheduled_post(RUN, "reel", SLOT.astimezone(UTC).isoformat(), [])
    from src import own_time
    assert own_time.move(db, own_time._target(db, f"b{reel}"), SLOT + timedelta(days=1, hours=7))
    moved = next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok")
    assert datetime.fromisoformat(moved["due_at"]) == SLOT + timedelta(days=1, hours=9)
    text, _ = posting_view.confirm_cancel(db, reel)
    assert "Its Reel, carousel and TikTok bookings are all cancelled" in text
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    c.cancel_post(reel)
    assert db.list_scheduled_posts(("cancelled",), run_id=RUN)[-1]["kind"] in ("reel", "tiktok")
    assert {p["kind"] for p in db.list_scheduled_posts(("cancelled",), run_id=RUN)} == {"reel", "tiktok"}


def test_the_tiktok_is_cancelled_alone_from_the_episode_page_once(review, monkeypatch, tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    _published_reel(db)
    text, buttons = posting_view.posting_episode(db, RUN)
    assert "🎵 <b>TikTok</b> · booked" in text
    cancel = [b for row in buttons for b in row if b["text"] == "⏹ Cancel TikTok"]
    assert cancel and cancel[0]["callback_data"] == f"cancelask:{posts[0]['id']}"
    assert all(len(b["callback_data"].encode()) <= 64 for row in buttons for b in row)
    ask, _ = posting_view.confirm_cancel(db, posts[0]["id"])
    assert "Only this TikTok booking is cancelled." in ask
    assert c.cancel_post(posts[0]["id"]).startswith("⏹ TikTok cross-post booking cancelled")
    assert c.cancel_post(posts[0]["id"]) == "⏹ That booking is no longer pending."   # a replayed tap does nothing
    assert not [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]   # its rows freed


def test_a_reel_that_did_not_post_never_posts_its_tiktok(review, monkeypatch, tiktok_on):
    db, _ = review
    sent = Sent()
    monkeypatch.setattr("src.publisher.requests.post", sent)
    c, _, posts = _booked_tiktok(db, monkeypatch)
    db.update_run(RUN, "failed")                                   # the Reel's slot failed
    c._post_one_due(posts[0], (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC))
    assert sent.calls == [] and db.list_scheduled_posts(("cancelled",), run_id=RUN)[0]["detail"] == {
        "reason": "the Reel did not post"}
    # and the Reel's own failure at its slot cancels it with the carousel
    db.update_run(RUN, "scheduled")
    tiktok = db.add_scheduled_post(RUN, "tiktok", (SLOT + timedelta(hours=2)).astimezone(UTC).isoformat(), [])
    reel = db.add_scheduled_post(RUN, "reel", SLOT.astimezone(UTC).isoformat(), [])
    monkeypatch.setattr(c, "_publish_booking", lambda *a, **k: {"status": "failed", "publish_result": {"error": "x"}})
    c._post_one_due(next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["id"] == reel),
                    (SLOT + timedelta(minutes=1)).astimezone(UTC))
    assert next(p for p in db.list_scheduled_posts(("cancelled",), run_id=RUN) if p["id"] == tiktok)
    assert sent.calls == []


# ------------------------------------------------------------------ posting
class Settings:
    """requests.get stand-in for Upload-Post's TikTok settings: the account's privacy_level_options, or an error."""

    def __init__(self, options=("SELF_ONLY", "FOLLOWER_OF_CREATOR"), fail=False):
        self.options, self.fail, self.calls = list(options), fail, []

    def __call__(self, url, headers=None, params=None, timeout=None, **kw):
        self.calls.append({"url": url, "params": params})
        if self.fail:
            raise publisher.requests.ConnectionError("no route to host")
        return SimpleNamespace(status_code=200, json=lambda: {"success": True, "settings": {
            "creator": "acct", "privacy_level_options": list(self.options)}})


def _live(db, monkeypatch, label_on=True, settings=None):
    sent = Sent()
    monkeypatch.setattr("src.publisher.requests.post", sent)
    monkeypatch.setattr("src.publisher.requests.get", settings or Settings())
    monkeypatch.setattr(ai_label, "assess_video", lambda master, payload, cover=None: {
        "on": label_on, "reasons": ["an illustration"] if label_on else [], "ai": [], "unknown": []})
    c, _, posts = _booked_tiktok(db, monkeypatch)
    _published_reel(db)
    return c, sent, posts[0]


@pytest.mark.parametrize("label_on", [True, False])
def test_the_tiktok_goes_to_upload_post_once_with_tiktoks_fields_and_the_reels_ai_label(review, monkeypatch,
                                                                                       tiktok_on, label_on):
    db, run_dir = review
    c, sent, post = _live(db, monkeypatch, label_on)
    c._post_one_due(post, (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC))
    assert len(sent.calls) == 1
    call = sent.calls[0]
    text = _tiktok_text(db)
    key = publisher.tiktok_key(RUN, post["id"], text)
    assert call["url"].endswith("/upload") and call["headers"]["Idempotency-Key"] == key
    assert call["data"] == [("user", "u"), ("platform[]", "tiktok"), ("title", text), ("tiktok_title", text),
                            ("privacy_level", "SELF_ONLY"),
                            ("post_mode", "DIRECT_POST"), ("is_aigc", "true" if label_on else "false"),
                            ("async_upload", "true"), ("request_id", key)]
    assert call["files"]["video"][0] == "master.mp4"
    assert key == f"{RUN}-tiktok-b{post['id']}-" + __import__("hashlib").sha256(text.encode()).hexdigest()[:8]
    booking = next(p for p in db.list_scheduled_posts(("published",), run_id=RUN) if p["kind"] == "tiktok")
    assert booking["id"] == post["id"]
    pub = [p for p in db.list_publications(RUN) if p["channel"] == publisher.TIKTOK_CHANNEL]
    assert [p["status"] for p in pub] == ["published"]
    assert json.loads(pub[0]["response_payload_json"])["is_aigc"] is label_on
    assert any(n.startswith("✅ TikTok posted for") and "tiktok.example" in n for n in c.notices)
    # the receipt's link is the TikTok's own, on the episode page; never the Reel's
    assert "tiktok.example" in control._post_links(db, RUN, "tiktok")
    assert "tiktok.example" not in control._post_links(db, RUN, "reel")
    assert "🎵 <b>TikTok</b> · posted" in posting_view.posting_episode(db, RUN)[0]
    rows = [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]
    assert [r["state"] for r in rows] == ["published"]
    c._post_one_due(booking, (SLOT + timedelta(hours=2, minutes=2)).astimezone(UTC))
    assert len(sent.calls) == 1                                   # a settled booking is never sent again


def test_a_dry_run_records_the_tiktok_request_and_sends_nothing(review, monkeypatch, tiktok_on):
    db, run_dir = review
    _send_card(db, monkeypatch)
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: 1 / 0)
    mp = MetaPublisher(db, publishers=[UploadPostPublisher(api_key="k", user="u")])
    video = run_dir / "master.mp4"
    env = mp.build_envelope(RUN, video, run_dir / "thumbnail_cover.jpg", run_dir / "thumbnail_cover.jpg", PAYLOAD)
    res = mp.publish_tiktok(env, "dry-run", dry_run=True)
    assert res["status"] == "simulated"
    pub = [p for p in db.list_publications(RUN) if p["channel"] == publisher.TIKTOK_CHANNEL]
    envelope = json.loads(pub[0]["response_payload_json"])["envelope"]
    assert pub[0]["status"] == "simulated" and envelope["text"] == _tiktok_text(db)
    assert ["privacy_level", "SELF_ONLY"] in envelope["fields"] and ["platform[]", "tiktok"] in envelope["fields"]
    assert ["is_aigc", "true" if env["ai_label"]["on"] else "false"] in envelope["fields"]
    assert not [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]   # dry: no rows


def test_a_caption_the_card_did_not_show_is_never_posted(review, monkeypatch, tiktok_on):
    db, _ = review
    c, sent, post = _live(db, monkeypatch)
    record = publishable.load_record(db, RUN)
    record["copy"]["tiktok.caption"] = "Another text."
    publishable.save_record(db, RUN, record)
    c._post_one_due(post, (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC))
    failed = next(p for p in db.list_scheduled_posts(("failed",), run_id=RUN) if p["kind"] == "tiktok")
    assert sent.calls == [] and "not what the review card showed" in failed["detail"]["error"]
    assert any("TikTok not posted" in n for n in c.notices)


def test_tiktok_posts_turned_off_or_a_missed_slot_never_post(review, monkeypatch, tiktok_on):
    db, _ = review
    c, sent, post = _live(db, monkeypatch)
    c._post_one_due(post, (SLOT + timedelta(hours=6)).astimezone(UTC))        # 4 h late: the daemon was off
    assert next(p for p in db.list_scheduled_posts(("expired",), run_id=RUN))["id"] == post["id"]
    other = db.add_scheduled_post(RUN, "tiktok", (SLOT + timedelta(hours=2)).astimezone(UTC).isoformat(), [])
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    c._post_one_due(next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["id"] == other),
                    (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC))
    assert next(p for p in db.list_scheduled_posts(("cancelled",), run_id=RUN))["detail"]["reason"] == (
        "TikTok posts were turned off (TIKTOK_POSTS)")
    assert sent.calls == []


def test_the_vendors_daily_and_per_minute_limits_hold_the_tiktok_booked(review, monkeypatch, tiktok_on):
    db, _ = review
    c, sent, post = _live(db, monkeypatch)
    now = (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC)
    with db._conn() as conn:
        for n in range(publisher.TIKTOK_DAY_LIMIT):   # fifteen in the last 24 hours, one of them unknown
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, "
                         "created_at) VALUES ('stone_city', 'other', ?, ?, '{}', ?)",
                         (publisher.TIKTOK_CHANNEL, "unknown" if n == 0 else "published",
                          (now - timedelta(hours=1 + n)).isoformat()))
    c._post_one_due(post, now)
    held = next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok")
    assert sent.calls == [] and "at most 15 posts a day" in held["detail"]["held"]
    assert sum("TikTok not posted yet" in n for n in c.notices) == 1
    c._post_one_due(held, now + timedelta(minutes=1))
    assert sum("TikTok not posted yet" in n for n in c.notices) == 1   # said once
    with db._conn() as conn:
        conn.execute("DELETE FROM publications WHERE run_id = 'other'")
        for n in range(publisher.TIKTOK_MINUTE_LIMIT):
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, "
                         "created_at) VALUES ('stone_city', 'other', ?, 'published', '{}', ?)",
                         (publisher.TIKTOK_CHANNEL, (now - timedelta(seconds=10 + n)).isoformat()))
    assert "6 posts a minute" in c.publisher.tiktok_room(now)
    assert c.publisher.tiktok_room(now + timedelta(minutes=2)) == ""


def test_slots_and_the_dry_run_receipt_name_the_tiktok(review, monkeypatch, tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    text, _ = posting_view.slots_screen(db, now=(SLOT - timedelta(days=1)).astimezone(UTC))
    assert "🎵 TikTok" in text
    stamped = []
    c.telegram_bot = SimpleNamespace(stamp_review_outcome=lambda run_id, text: stamped.append(text))
    c._stamp_review(RUN, "simulated", {"tiktok": {"status": "simulated"}})
    assert "Simulated: Reel, TikTok." in stamped[0]
    c._stamp_review(RUN, "simulated", {"tiktok": {"status": "failed", "error": "the card did not list it"}})
    assert "TikTok: the card did not list it" in stamped[1]



# ------------------------------------------------------------------ round 2 (lander, 2026-12-06)
def test_a_privacy_level_the_account_does_not_offer_holds_the_tiktok_naming_the_levels(review, monkeypatch, tiktok_on):
    db, _ = review
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "PUBLIC_TO_EVERYONE")
    settings = Settings(options=("SELF_ONLY", "FOLLOWER_OF_CREATOR"))
    c, sent, post = _live(db, monkeypatch, settings=settings)
    now = (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC)
    c._post_one_due(post, now)
    held = next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok")
    assert sent.calls == [] and settings.calls[0]["url"].endswith("/uploadposts/tiktok/settings")
    assert settings.calls[0]["params"] == {"user": "u"}
    assert ("does not offer the privacy level PUBLIC_TO_EVERYONE (it offers SELF_ONLY, FOLLOWER_OF_CREATOR)"
            in held["detail"]["held"])
    assert sum("TikTok not posted yet" in n and "SELF_ONLY, FOLLOWER_OF_CREATOR" in n for n in c.notices) == 1
    c._post_one_due(held, now + timedelta(minutes=1))
    assert sent.calls == [] and len(settings.calls) == 1          # read once a day, kept in the settings
    settings.options.append("PUBLIC_TO_EVERYONE")                 # the account offers it now
    c._post_one_due(_tiktok(db, "pending"), now + timedelta(hours=2))   # the same day: the kept list
    assert len(settings.calls) == 1
    db.set_setting(publisher.TIKTOK_OPTIONS_KEY, "")
    c._post_one_due(_tiktok(db, "pending"), now + timedelta(minutes=2))
    assert len(sent.calls) == 1 and ("privacy_level", "PUBLIC_TO_EVERYONE") in sent.calls[0]["data"]
    assert len(settings.calls) == 2


def test_a_failed_settings_read_never_posts_and_is_read_again_next_pass(review, monkeypatch, tiktok_on):
    db, _ = review
    settings = Settings(fail=True)
    c, sent, post = _live(db, monkeypatch, settings=settings)
    now = (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC)
    c._post_one_due(post, now)
    held = next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["kind"] == "tiktok")
    assert sent.calls == [] and "allowed privacy levels could not be read" in held["detail"]["held"]
    assert not db.get_setting(publisher.TIKTOK_OPTIONS_KEY)        # a failed read is not kept
    settings.fail = False
    c._post_one_due(held, now + timedelta(minutes=1))
    assert len(settings.calls) == 2 and len(sent.calls) == 1
    assert next(p for p in db.list_scheduled_posts(("published",), run_id=RUN) if p["kind"] == "tiktok")


def test_an_unknown_tiktok_is_settled_once_through_the_bot(review, monkeypatch, tiktok_on, tmp_path):
    db, _ = review
    c, sent, post = _live(db, monkeypatch)

    uploads = []

    def timeout(*a, **k):
        uploads.append(1)
        raise publisher.requests.ReadTimeout("read timed out")
    monkeypatch.setattr("src.publisher.requests.post", timeout)
    c._post_one_due(post, (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC))
    unknown = next(p for p in db.list_scheduled_posts(("unknown",), run_id=RUN) if p["kind"] == "tiktok")
    assert any("Not sure the TikTok posted" in n for n in c.notices)
    _, buttons = posting_view.posting_episode(db, RUN)
    keys = [b["callback_data"] for row in buttons for b in row]
    assert f"ttok:{unknown['id']}" in keys and f"ttno:{unknown['id']}" in keys
    assert not [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"
                and r["state"] == "published"]
    from tests.test_tg_g4_fix import _bot, _tap
    bot, wire, _, handle = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    wire.messages[42] = {"text": "panel"}
    _tap(bot, handle, 42, f"ttok:{unknown['id']}")
    assert "Recorded: the TikTok posted." in wire.messages[42]["text"]
    assert next(p for p in db.list_scheduled_posts(("published",), run_id=RUN) if p["kind"] == "tiktok")
    rows = [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]
    assert [r["state"] for r in rows] == ["published"]
    _tap(bot, handle, 42, f"ttno:{unknown['id']}")              # the other old button: nothing changes
    assert "Nothing changed: this TikTok is posted." in wire.messages[42]["text"]
    assert next(p for p in db.list_scheduled_posts(("published",), run_id=RUN) if p["kind"] == "tiktok")
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    assert all(k in SCREENS and SCREENS[k][2] == "cposts:" and k in NOT_REPLAYABLE for k in ("ttok", "ttno"))
    assert sent.calls == [] and len(uploads) == 1                 # sent once, never re-sent (review B2)


def test_a_tiktok_caption_over_2200_characters_is_never_posted(review, monkeypatch, tiktok_on):
    db, _ = review
    _send_card(db, monkeypatch)
    meta = publishable.envelope_metadata(PAYLOAD, TOPIC)
    long = "x" * (publisher.TIKTOK_CAPTION_MAX + 1)
    record = publishable.load_record(db, RUN)
    record["copy"]["tiktok.caption"] = long
    publishable.save_record(db, RUN, record)
    monkeypatch.setattr(publisher, "tiktok_fields", lambda meta: {"caption": long, "first_comment": ""})
    with pytest.raises(ValueError, match="2201 characters; TikTok takes at most 2200"):
        publishable.tiktok_caption(db, RUN, meta)



# ------------------------------------------------------------------ round 3 (review QF-152, lander rulings)
def _slot_now():
    return (SLOT + timedelta(hours=2, minutes=1)).astimezone(UTC)


def _tiktok(db, *statuses):
    return next(p for p in db.list_scheduled_posts(statuses, run_id=RUN) if p["kind"] == "tiktok")


def test_the_privacy_level_the_card_recorded_binds_the_upload(review, monkeypatch, tiktok_on):
    db, _ = review
    c, sent, post = _live(db, monkeypatch, settings=Settings(options=("SELF_ONLY", "PUBLIC_TO_EVERYONE")))
    assert publishable.load_record(db, RUN)["tiktok"]["privacy_level"] == "SELF_ONLY"
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "PUBLIC_TO_EVERYONE")   # changed after the approval
    c._post_one_due(post, _slot_now())
    held = _tiktok(db, "pending")
    assert sent.calls == []                                       # never posted at either level
    assert ("privacy level changed since you approved it (the card said SELF_ONLY, TIKTOK_PRIVACY_LEVEL is now "
            "PUBLIC_TO_EVERYONE): approve again" in held["detail"]["held"])
    # a booking made now says the card's level, and that it is held
    db.update_scheduled_post(held["id"], "cancelled", detail={"reason": "the Reel did not post"})
    line = c._book_tiktok(db.get_run(RUN), SLOT)
    assert line[0].endswith("(private, only the account sees it; held at its slot: TIKTOK_PRIVACY_LEVEL is now "
                            "PUBLIC_TO_EVERYONE)")
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "SELF_ONLY")             # set back: the card's level posts
    c._post_one_due(_tiktok(db, "pending"), _slot_now())
    assert len(sent.calls) == 1 and ("privacy_level", "SELF_ONLY") in sent.calls[0]["data"]


@pytest.mark.parametrize("error", [
    publisher.requests.ReadTimeout("read timed out"),
    publisher.requests.ConnectionError("('Connection aborted.', RemoteDisconnected('Remote end closed connection'))"),
    publisher.requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead"),
])
def test_an_error_after_the_upload_was_sent_is_unknown_sent_once_and_never_rebooked(review, monkeypatch, tiktok_on,
                                                                                   error):
    db, _ = review
    c, _, post = _live(db, monkeypatch)
    uploads = []

    def post_once(*a, **k):
        uploads.append(1)
        raise error
    monkeypatch.setattr("src.publisher.requests.post", post_once)
    c._post_one_due(post, _slot_now())
    assert len(uploads) == 1 and _tiktok(db, "unknown")["id"] == post["id"]
    assert [p["status"] for p in db.list_publications(RUN) if p["channel"] == publisher.TIKTOK_CHANNEL] == ["unknown"]
    assert c._book_tiktok(db.get_run(RUN), SLOT) == []           # never booked again under a new key


def test_only_a_connection_never_made_is_tried_again_and_an_explicit_rejection_is_failed(review, monkeypatch,
                                                                                       tiktok_on):
    db, _ = review
    c, _, post = _live(db, monkeypatch)
    uploads = []
    never = publisher.requests.ConnectionError(
        "HTTPSConnectionPool: Max retries exceeded (Caused by NewConnectionError('Failed to establish a new "
        "connection'))")

    def refused(*a, **k):
        uploads.append(1)
        raise never
    monkeypatch.setattr("src.publisher.requests.post", refused)
    c._post_one_due(post, _slot_now())
    assert len(uploads) == 2 and _tiktok(db, "failed")["id"] == post["id"]
    other = db.add_scheduled_post(RUN, "tiktok", (SLOT + timedelta(hours=2)).astimezone(UTC).isoformat(), [])
    rejections = []

    def rejected(*a, **k):
        rejections.append(1)
        return SimpleNamespace(status_code=400, json=lambda: {
            "success": False, "error": "tiktok_privacy_unavailable", "message": "privacy level not available"})
    monkeypatch.setattr("src.publisher.requests.post", rejected)
    c._post_one_due(next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["id"] == other),
                    _slot_now())
    failed = next(p for p in db.list_scheduled_posts(("failed",), run_id=RUN) if p["id"] == other)
    assert len(rejections) == 1 and "privacy level not available" in failed["detail"]["error"]
    # an answer that does not say (a gateway page, no success flag) may have posted: unknown, not failed
    third = db.add_scheduled_post(RUN, "tiktok", (SLOT + timedelta(hours=2)).astimezone(UTC).isoformat(), [])
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: (_ for _ in ()).throw(ValueError("not json")), text="<html>gateway</html>"))
    c._post_one_due(next(p for p in db.list_scheduled_posts(("pending",), run_id=RUN) if p["id"] == third),
                    _slot_now())
    assert next(p for p in db.list_scheduled_posts(("unknown",), run_id=RUN) if p["id"] == third)


def test_a_tiktok_you_cancelled_is_never_booked_again_but_one_cancelled_with_its_reel_is(review, monkeypatch,
                                                                                       tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    c.cancel_post(posts[0]["id"])
    # Book again / Retry Reel: your cancel stands, and the receipt says so (cand14 review S1)
    assert c._book_tiktok(db.get_run(RUN), SLOT) == ["🎵 TikTok: not booked (you cancelled it)"]
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET detail_json = ? WHERE id = ?",
                     (json.dumps({"reason": "the Reel did not post"}), posts[0]["id"]))
    assert c._book_tiktok(db.get_run(RUN), SLOT)[0].startswith("🎵 TikTok: ")   # rebooked after a Reel retry


@pytest.mark.parametrize("body, said", [
    ({"success": False, "error": "account not connected", "privacy_level_options": ["SELF_ONLY"]}, "did not give"),
    ({"error": "token expired", "privacy_level_options": ["SELF_ONLY"]}, "did not give"),
    ({"accounts": [{"user": "other", "privacy_level_options": ["PUBLIC_TO_EVERYONE"]},
                   {"user": "nobody", "privacy_level_options": ["SELF_ONLY"]}]}, "none for this account"),
    ({"privacy_level_options": ["self_only", "Only me"]}, "no privacy level TikTok defines"),
    ({"privacy_level_options": [{"label": "Only me"}, None, ["SELF_ONLY"]]}, "no privacy level TikTok defines"),
    ({"success": True}, "no privacy_level_options"),
])
def test_the_settings_reader_fails_closed_on_an_answer_it_cannot_trust(body, said, monkeypatch):
    monkeypatch.setattr("src.publisher.requests.get",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: body))
    with pytest.raises(publisher.PublishFailed, match=said):
        UploadPostPublisher(api_key="k", user="u").tiktok_privacy_options()


def test_the_settings_reader_takes_our_accounts_entry_from_a_multi_account_answer(monkeypatch):
    body = {"success": True, "accounts": [
        {"user": "other", "privacy_level_options": ["PUBLIC_TO_EVERYONE"]},
        {"user": "u", "privacy_level_options": ["SELF_ONLY", {"value": "FOLLOWER_OF_CREATOR"}, "bogus"]}]}
    monkeypatch.setattr("src.publisher.requests.get",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: body))
    assert UploadPostPublisher(api_key="k", user="u").tiktok_privacy_options() == ["SELF_ONLY", "FOLLOWER_OF_CREATOR"]


def test_a_tiktok_booking_error_never_costs_the_reel_its_carousel(review, monkeypatch, tiktok_on):
    db, run_dir = review
    _send_card(db, monkeypatch)
    (run_dir / "carousel").mkdir(exist_ok=True)
    Image.new("RGB", (20, 20)).save(run_dir / "carousel" / "carousel_slide_01.jpg")
    c = _coordinator(db)

    def broken(*a, **k):
        raise KeyError("topic_id")
    monkeypatch.setattr(publishable, "envelope_metadata", broken)
    lines = c._book_followers(RUN, run_dir, SLOT)
    assert any("Carousel" in x for x in lines) and any(x.startswith("🎵 TikTok: not booked") for x in lines)
    assert [p["kind"] for p in db.list_scheduled_posts(("pending", "waiting"), run_id=RUN)] == ["carousel"]
    assert sum("TikTok not booked" in n for n in c.notices) == 1


def test_it_posted_after_an_interrupted_upload_records_the_tiktoks_own_caption(review, monkeypatch, tiktok_on):
    db, _ = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    db.update_scheduled_post(posts[0]["id"], "unknown", detail={"error": "the upload was interrupted"})
    posting_view.tiktok_settle(db, posts[0]["id"], posted=True)
    rows = [r for r in content_ledger._live_rows(db, "caption") if r["platform"] == "tiktok"]
    assert {r["detail"]["text"] for r in rows} == {content_ledger.normalize_caption(_tiktok_text(db))}
    assert {r["state"] for r in rows} == {"published"}


# ------------------------------------------------------------------ round 4 (review round 3 notes)
@pytest.mark.parametrize("body, said", [
    (["SELF_ONLY"], "not a record"),
    ("SELF_ONLY", "not a record"),
    ({"success": True, "data": {"privacy_level_options": ["SELF_ONLY"], "status": {"error": "token revoked"}}},
     "token revoked"),
    ({"success": True, "user": "other", "privacy_level_options": ["SELF_ONLY", "PUBLIC_TO_EVERYONE"]},
     "for this account"),
    ({"success": True, "accounts": [{"username": "other", "privacy_level_options": ["SELF_ONLY"]}]},
     "for this account"),
])
def test_round4_the_settings_reader_fails_closed_on_lists_nested_errors_and_another_account(body, said, monkeypatch):
    monkeypatch.setattr("src.publisher.requests.get",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: body))
    with pytest.raises(publisher.PublishFailed, match=said):
        UploadPostPublisher(api_key="k", user="u").tiktok_privacy_options()


def test_round4_a_list_settings_answer_holds_the_booking_without_a_claim_left_behind(review, monkeypatch, tiktok_on):
    db, _ = review
    c, sent, post = _live(db, monkeypatch)
    monkeypatch.setattr("src.publisher.requests.get",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: ["SELF_ONLY"]))
    c._post_one_due(post, _slot_now())
    held = _tiktok(db, "pending")                                # never left "posting", never "unknown"
    assert sent.calls == [] and "could not be read" in held["detail"]["held"]
    assert not db.list_scheduled_posts(("posting", "unknown"), run_id=RUN)
    assert not any("Not sure the TikTok posted" in n for n in c.notices)


def test_round4_a_dry_run_with_a_changed_privacy_level_says_the_tiktok_was_held(review, monkeypatch, tiktok_on):
    db, run_dir = review
    _send_card(db, monkeypatch)
    monkeypatch.setattr(config, "TIKTOK_PRIVACY_LEVEL", "PUBLIC_TO_EVERYONE")
    mp = MetaPublisher(db, publishers=[UploadPostPublisher(api_key="k", user="u")])
    env = mp.build_envelope(RUN, run_dir / "master.mp4", run_dir / "thumbnail_cover.jpg",
                            run_dir / "thumbnail_cover.jpg", PAYLOAD)
    res = mp.publish_tiktok(env, "dry-run", dry_run=True)
    assert res["status"] == "held" and not [p for p in db.list_publications(RUN)
                                            if p["channel"] == publisher.TIKTOK_CHANNEL]
    c = _coordinator(db)
    stamped = []
    c.telegram_bot = SimpleNamespace(stamp_review_outcome=lambda run_id, text: stamped.append(text))
    c._stamp_review(RUN, "simulated", {"tiktok": res})
    assert ("TikTok: held, not simulated: the TikTok privacy level changed since you approved it (the card said "
            "SELF_ONLY, TIKTOK_PRIVACY_LEVEL is now PUBLIC_TO_EVERYONE)") in stamped[0]
