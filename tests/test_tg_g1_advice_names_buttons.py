"""TG G1 round 3d: every hold or refusal reason, on every Telegram surface that says it, names only actions whose button
is on that same screen (or names none and says plainly why nothing is done there).

Each case drives the real path (the posting pass, the command dispatch, the review panel's and the cards' taps, the
review video's background send, the timeout notice) and walks the reasons that surface can show."""
import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src import config, control, publishable, telegram_bot
from src import telegram_state as ts
from src.release import ReleaseBlocked
from tests import test_tg_g1_fix_2026_12_05 as base
from tests.test_tg_g1_fix_2026_12_05 import _approved, _coordinator, _tap_on

chat, cards = base.chat, base.cards

# Every action the bot's buttons offer, as the words that name it
ACTIONS = {
    "make a new version": r"make a new version", "resend": r"\bresend\b", "undo": r"\bundo\b",
    "cancel booking": r"cancel (the )?booking", "retry": r"\bretry\b", "post for real": r"post for real",
    "edit text": r"edit text", "re-render": r"\bre-render\b", "regenerate": r"\bregenerate\b",
    "reject": r"\breject\b", "recheck": r"\brecheck\b", "back to the queue": r"back to the queue",
}


def advice_names_its_buttons(text: str, buttons) -> None:
    """Every action the words name is a button on that screen."""
    words = re.sub(r"<[^>]+>", "", str(text)).lower()
    labels = " | ".join(str(b.get("text", "")) for row in (buttons or []) for b in (row if isinstance(row, list)
                                                                                     else [row])).lower()
    for action, pattern in ACTIONS.items():
        if re.search(pattern, words):
            assert re.search(pattern, labels) or action in labels, (
                f"{action!r} is advised but not on the screen\n  words: {words[:300]}\n  buttons: {labels}")


# ------------------------------------------------------------------------------------------------ the reasons
def _legacy(chat):
    root, _ = _approved(chat)
    record = ts.get(chat.db, publishable.REVIEW_COPY, "rev_a")
    legacy = {k: v for k, v in record.items() if k not in ("copy_digest", "release_digest")}
    legacy["copy"] = {**legacy["copy"], "reel.caption": "Words the card never derived from this payload"}
    ts.put(chat.db, publishable.REVIEW_COPY, "rev_a", legacy)
    import main
    main.resume_reviews(_coordinator(chat), lambda run_id, resend: None)
    return root


def _changed(chat):
    root, _ = _approved(chat)
    (root / "master.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nChanged words.\n", encoding="utf-8")
    return root


def _copy_gone(chat):
    root, _ = _approved(chat)
    with chat.db._conn() as conn:
        conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (publishable.REVIEW_COPY, "rev_a"))
    return root


REASONS = {"legacy": _legacy, "changed": _changed, "copy-gone": _copy_gone}


def _posting(chat):
    co = _coordinator(chat)
    co.schedule_posts, co.only_promoted, co.alerts = True, False, []
    co.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    co._alert = lambda text, buttons=None, **kw: co.alerts.append((text, buttons or kw.get("actions")))
    return co


# ------------------------------------------------------------------------------------------------ the surfaces
@pytest.mark.parametrize("reason", [*REASONS, "release-gate"])
def test_a_blocked_reel_booking_and_its_episode(chat, reason):
    from src.posting_view import posting_episode
    REASONS.get(reason, _approved)(chat)
    slot = datetime.now(UTC) - timedelta(minutes=1)
    chat.db.update_run("rev_a", "scheduled")
    chat.db.add_scheduled_post("rev_a", "reel", slot.isoformat(), [])
    co = _posting(chat)
    if reason == "release-gate":
        co.publish_run = lambda rid, **k: (_ for _ in ()).throw(ReleaseBlocked("Release blocked: provenance: x"))
    else:
        co.publish_run = lambda rid, **k: co._require_binding(rid)
    co.post_due(now=slot + timedelta(minutes=1))
    assert chat.db.list_scheduled_posts(("blocked",), run_id="rev_a")
    advice_names_its_buttons(*co.alerts[-1])
    advice_names_its_buttons(*posting_episode(chat.db, "rev_a"))


@pytest.mark.parametrize("reason", REASONS)
def test_a_carousel_after_the_live_reel(chat, reason):
    root = REASONS[reason](chat)
    chat.db.update_run("rev_a", "published")
    slot = datetime.now(UTC) - timedelta(minutes=1)
    post = chat.db.add_scheduled_post("rev_a", "carousel", slot.isoformat(), [str(root / "thumbnail_cover.jpg")])
    co = _posting(chat)
    booking = next(p for p in chat.db.list_scheduled_posts(("pending",)) if p["id"] == post)
    co._post_photos(booking, chat.db.get_run("rev_a"), "carousel")
    said = [a for a in co.alerts if "not posted" in a[0]]
    assert said, co.alerts
    advice_names_its_buttons(*said[-1])


@pytest.mark.parametrize("step", ["fbcaptions", "fbcover", "ytthumb", "ytshort"])
@pytest.mark.parametrize("reason", REASONS)
def test_finishing_steps_on_the_live_reel(chat, monkeypatch, reason, step):
    REASONS[reason](chat)
    chat.db.update_run("rev_a", "published")
    topic = chat.db.get_run("rev_a")["topic_id"]
    chat.db.record_publication(topic, "rev_a", "facebook", "published",
                               {"post_urls": {"facebook": "https://example.invalid/reel/123"}})
    chat.db.record_publication(topic, "rev_a", "youtube-shorts", "published" if step == "ytthumb" else "failed",
                               {"post_urls": {"youtube": "https://youtube.com/shorts/abcdefgh"}})
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    co = _coordinator(chat)
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions={
        "fbcaptions": co.add_facebook_captions, "fbcover": co.set_facebook_cover,
        "ytthumb": co.set_youtube_thumbnail, "ytshort": co.post_youtube_short})
    reply = handler(step, chat.db.run_key("rev_a"))
    text, rows = reply if isinstance(reply, tuple) else (str(reply), [])
    assert "already live" in text, text[:200]
    advice_names_its_buttons(text, rows)


@pytest.mark.parametrize("screen", ["postreal", "postnowask"])
@pytest.mark.parametrize("reason", [*REASONS, "release-gate"])
def test_post_for_real_and_post_now_refusals(chat, monkeypatch, reason, screen):
    from src import publisher
    for cls in (publisher.InstagramGraphPublisher, publisher.FacebookPageReelsPublisher):
        monkeypatch.setattr(cls, "configured", lambda self: True)
    root = REASONS.get(reason, lambda c: _approved(c)[0])(chat)
    if reason == "release-gate":
        (root / "release_report.json").unlink()
    chat.db.update_run("rev_a", "simulated")
    text, rows = control.make_command_handler(chat.db, lambda: None, lambda: "")(screen, chat.db.run_key("rev_a"))
    assert "Not offered" in text
    advice_names_its_buttons(text, rows)


def test_a_stale_post_for_real_confirmation(chat):
    _approved(chat)
    chat.db.update_run("rev_a", "simulated")
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions={"promote": lambda r: "ok"})
    text, rows = handler("promote", chat.db.run_key("rev_a") + ":notatoken")
    assert "Not posted" in text
    advice_names_its_buttons(text, rows)


def test_the_review_panels_refused_decision(chat):
    root, _ = chat.review("rev_a")
    mid = chat.send("rev_a")
    approve = chat.wire.button(chat.db, mid, "v2.ok")
    (root / "master.mp4").write_bytes(b"another cut entirely")         # the delivered copy no longer verifies
    chat.tap(approve, mid)
    assert chat.decision("rev_a") == "pending"
    markup = chat.wire.msgs[chat.bot.review.message()]["reply_markup"]
    rows = (json.loads(markup) if isinstance(markup, str) else markup)["inline_keyboard"]
    advice_names_its_buttons(chat.wire.answers[-1], rows)
    assert "resend" in chat.wire.answers[-1].lower()


@pytest.mark.parametrize("layout", ["v2", "legacy"])
def test_a_review_cards_refused_decision(cards, monkeypatch, layout):
    chat = cards
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", layout == "v2", raising=False)
    root, _ = chat.review("rev_a")
    mid = chat.send("rev_a")
    shown = json.loads(chat.wire.msgs[mid]["reply_markup"])
    approve = chat.wire.button(chat.db, mid, "approve")
    (root / "master.mp4").write_bytes(b"another cut entirely")
    _tap_on(chat, approve, mid, reply_markup=shown, **({"video": {"file_id": "v"}} if layout == "v2" else {}))
    assert chat.decision("rev_a") == "pending"
    rows = json.loads(chat.wire.msgs[mid]["reply_markup"])["inline_keyboard"]
    advice_names_its_buttons(chat.wire.answers[-1], rows)


def test_a_refused_undo_on_a_v2_card(cards):
    chat = cards
    root, _ = chat.review("rev_a")
    mid = chat.send("rev_a")
    chat.wire.answers.clear()
    _tap_on(chat, chat.wire.button(chat.db, mid, "approve"), mid, video={"file_id": "v"})
    assert chat.decision("rev_a") == "approved"
    (root / "master.mp4").write_bytes(b"another cut entirely")
    _tap_on(chat, chat.wire.button(chat.db, mid, "undoappr"), mid, video={"file_id": "v"})
    rows = json.loads(chat.wire.msgs[mid]["reply_markup"])["inline_keyboard"]
    advice_names_its_buttons(chat.wire.answers[-1], rows)


@pytest.mark.parametrize("clean", [True, False], ids=["clean-chat", "earlier-chat"])
def test_the_timeout_notice(chat, monkeypatch, clean):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean, raising=False)
    chat.review("rev_a")
    said = []
    chat.bot.notify = lambda text, **kw: said.append((text, kw.get("buttons") or kw.get("actions"))) or 1
    chat.bot.timeout_notice("rev_a")
    advice_names_its_buttons(*said[-1])


@pytest.mark.parametrize("clean", [True, False], ids=["clean-chat", "earlier-chat"])
def test_a_review_video_that_cannot_be_sent(chat, monkeypatch, clean):
    from src.video_composer import VideoComposer
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean, raising=False)
    root, payload = chat.review("rev_a")
    with (root / "master.mp4").open("wb") as f:
        f.truncate(ts.TELEGRAM_VIDEO_LIMIT + 1024)

    def fail(master, proxy):
        raise RuntimeError("ffmpeg exited with status 1")
    monkeypatch.setattr(VideoComposer, "make_review_proxy", staticmethod(fail))
    said = []
    bot = SimpleNamespace(notify=lambda text, **kw: said.append((text, kw.get("buttons") or kw.get("actions"))) or 1,
                          send_approval_request=lambda *a: None)
    telegram_bot.send_prepared_review(bot, chat.db, chat.db.get_run("rev_a"), root / "thumbnail_cover.jpg", payload)
    failure = [s for s in said if "Review not sent" in s[0]]
    assert failure
    advice_names_its_buttons(*failure[-1])


def test_the_vocabulary_catches_an_absent_button():
    with pytest.raises(AssertionError):
        advice_names_its_buttons("Not posted. Make a new version: it comes to you for review first.",
                                 [[{"text": "📋 Details"}]])
    advice_names_its_buttons("Nothing to do here: it was approved before this check existed.", [])


# ------------------------------------------------------------------------------------------------ round 3e
def _panel_rows(chat):
    markup = chat.wire.msgs[chat.bot.review.message()]["reply_markup"]
    return [b["text"] for row in (json.loads(markup) if isinstance(markup, str) else markup)["inline_keyboard"]
            for b in row]


def test_a_refused_reviews_resend_never_shows_on_the_next_review(chat):
    """R3D-1: after a refused decision on A, switching to B draws B without A's Resend."""
    root, _ = chat.review("rev_a")
    chat.review("rev_b")
    mid = chat.send("rev_a")
    chat.send("rev_b")
    mid = chat.bot.review.message()
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)
    approve = chat.wire.button(chat.db, chat.bot.review.message(), "v2.ok")
    (root / "master.mp4").write_bytes(b"another cut entirely")
    chat.tap(approve, chat.bot.review.message())
    assert "Resend for review" in _panel_rows(chat)                       # A: refused, its Resend shown
    chat.tap("rvp:" + chat.db.run_key("rev_b"), chat.bot.review.message())
    assert chat.bot.review.view()["run"] == "rev_b"
    assert "Resend for review" not in _panel_rows(chat)                   # B: nothing about it was refused


@pytest.mark.parametrize("clean", [True, False], ids=["clean-chat", "earlier-chat"])
def test_the_timeout_notice_and_the_reviews_list_agree(chat, monkeypatch, clean):
    """A timed-out review is decided after a resend, on the card it brings back: every surface says that."""
    from src import notice_conditions
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean, raising=False)
    chat.review("rev_a")
    chat.send("rev_a")
    with chat.db._conn() as conn:
        conn.execute("UPDATE approvals SET decision='timeout' WHERE run_id='rev_a'")
    chat.db.update_run("rev_a", "timeout")
    assert chat.db.timed_out_reviews()
    said = []
    chat.bot.notify = lambda text, **kw: said.append(text) or 1
    chat.bot.timeout_notice("rev_a")
    listed, rows = control.make_command_handler(chat.db, lambda: None, lambda: "")("creviews", "")
    conditions = [c["body"] for c in notice_conditions.current(chat.db) if "timed out" in c.get("title", "").lower()]
    for text in said + [listed] + conditions:
        words = re.sub(r"<[^>]+>", "", text).lower()
        assert "resend" in words and "reject it later" not in words and "or reject it" not in words, text
    assert any(b["callback_data"].startswith("resend:") for row in rows for b in row)   # the list resends it


@pytest.mark.parametrize("booked", [True, False])
def test_the_new_version_confirmation_mentions_booking_only_when_booked(chat, booked):
    from src.posting_view import confirm_new_version
    _approved(chat)
    chat.db.update_run("rev_a", "scheduled" if booked else "simulated")
    if booked:
        chat.db.add_scheduled_post("rev_a", "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [],
                                   status="blocked")
    text, _ = confirm_new_version(chat.db, "rev_a")
    assert ("booked again" in text) is booked and ("bookings are cancelled" in text) is booked
