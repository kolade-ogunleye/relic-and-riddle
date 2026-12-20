"""r5 integration (rc83): the seams between the three lanes merged on 8f03faaa.

- item4 (claude/r5-item4): an approved booking posts the copy recorded with its review card (publishable.APPROVED_COPY),
  the record names the release that wrote it (BUILT_BY, MADE_FROM), and a blocked Reel can be booked again.
- small fixes (claude/r5-small-fixes): the review card's slot line takes a ladder of close forms (CLOSE_FORMS), every
  operator surface names an asset as the operator knows it (asset_names.operator_text), item buttons open or act.
- fixes C (claude/r4-fixes-c): selection judges a sensitive topic on the day its run would post.

Each test puts one lane's record or text through another lane's code on one card, one post or one reply."""
from datetime import UTC, datetime, timedelta

import pytest

from src import asset_names, config, notifications, post_schedule, publishable, publisher, telegram_bot
from src.release import ReleaseBlocked
from tests import test_qf43_publishable_card as qf43
from tests import test_r5_approved_copy_posts as item4
from tests import test_ui01a_notifications_panel as ui01a
from tests.test_qf43_publishable_card import PAYLOAD, _send

FULL = dict(PAYLOAD, caption="A sentence of ordinary length for the caption. " * 16 + "\n#StoneCity",
            narration_script="Word " * 1136,
            qa_summary="QA findings\n" + "\n".join(f"· finding {n} " + "detail " * 12 for n in range(12)))


@pytest.fixture
def stone(tmp_path):
    """QF-43's run_stone review (tests/test_qf43_publishable_card.review)."""
    return qf43.review.__wrapped__(tmp_path)


@pytest.fixture
def zones(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")          # production's operator and audience zones
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)


def _with_payload(db, payload):
    """The run's payload replaced before its card is sent, its review media delivered for it again."""
    from src.telegram_state import put, review_fingerprint
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))


def _approved_envelope(db, run_dir, payload):
    video = run_dir / item4.VIDEO
    return publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, payload)


# ------------------------------------------------------------------ item4's record x the close ladder, on one card
def test_one_approved_card_keeps_its_record_whatever_close_form_its_slot_line_takes(stone, monkeypatch, zones):
    """The card the operator approved is drawn again at every hour with a booked slot (the slot line steps down the
    close ladder): the record it posts from is untouched, says this release wrote it (never "Made before this
    release"), its approval still stands, and the Reel sends the recorded strings."""
    from src.review_evidence import MADE_BEFORE_HOLD
    from src.telegram_state import publication_problem
    db, run_dir = stone
    _with_payload(db, FULL)
    _send(db, monkeypatch, FULL)
    record = publishable.load_record(db, "run_stone")
    assert record[publishable.BUILT_BY] == publishable.current_release()               # item4: who wrote it
    assert record[publishable.MADE_FROM] == publishable.copy_sources_digest(FULL)
    assert not publishable.made_before_release(record, FULL)
    approved = item4._approve(db)
    forms_used = set()
    for hour in range(24):
        now = datetime(2026, 12, 19, hour, 30, tzinfo=UTC)
        posted = dict(record, closes=(now + timedelta(seconds=config.APPROVAL_TIMEOUT_SECONDS)).isoformat(),
                      slot=post_schedule.next_reel_slot(now + timedelta(minutes=30)).isoformat(), posting="scheduled")
        card = telegram_bot.TelegramApprovalBot.format_card_text({**FULL, "_publish_copy": posted}, "run_stone")
        shown = [form for form in telegram_bot.CLOSE_FORMS if telegram_bot._schedule_line(posted, form) in card]
        assert shown, f"{hour:02d}Z: no form of the slot line on the card"                 # QF-43 / r5 review F1
        forms_used.add(shown[0])
        assert MADE_BEFORE_HOLD not in card, f"{hour:02d}Z"
    assert "whole" in forms_used and len(forms_used) > 1, forms_used                   # the ladder stepped down
    assert publishable.load_record(db, "run_stone") == record                          # drawing never rewrites it
    assert publishable.approved_card_copy(db, "run_stone") == approved
    assert publication_problem(db, "run_stone") is None                               # the binding still holds
    meta = _approved_envelope(db, run_dir, FULL)["metadata"]
    assert publisher.reel_fields(meta) == {"title": approved["reel.title"], "caption": approved["reel.caption"],
                                           "facebook_caption": approved["reel.facebook_caption"],
                                           "first_comment": approved["reel.first_comment"]}


# ------------------------------------------------------------------ operator_text never reaches the posted copy
def test_operator_text_names_assets_on_screens_but_never_alters_the_approved_copy_that_posts(stone, monkeypatch):
    """A caption that happens to hold what operator_text renames (a photo's file name): the screens name it as the
    operator knows it, and the approved post sends the recorded string as it is, character for character."""
    db, run_dir = stone
    caption = PAYLOAD["caption"] + "\nThe gate as drawn in 02_commons.jpg"
    payload = dict(PAYLOAD, caption=caption)
    assert asset_names.operator_text(caption) != caption                                # the naming would change it
    _with_payload(db, payload)
    _send(db, monkeypatch, payload)
    approved = item4._approve(db)
    assert "02_commons.jpg" in approved["reel.caption"]                                  # recorded as written
    meta = _approved_envelope(db, run_dir, payload)["metadata"]
    sent = publisher.reel_fields(meta)
    assert sent["caption"] == approved["reel.caption"] and "02_commons.jpg" in sent["caption"]
    assert publisher.facebook_text(meta) == approved["reel.facebook_caption"]
    assert meta[publishable.APPROVED_COPY] == approved                                  # nothing renamed on the way


# ------------------------------------------------------------------ Book again's reply: naming and labels
def _not_posted_item(db, bot, post_id):
    """The "Not posted" item main._block_booking posts for a blocked Reel, with blocked_buttons (Book again in them)."""
    from src.posting_view import BLOCKED_NEXT, blocked_buttons
    post = next(p for p in db.list_scheduled_posts(("blocked",)) if p["id"] == post_id)
    notifications.say(bot.notify, f"⛔ <b>Not posted</b> · {db.run_label('run_stone')}\n\nIts Reel was held at its slot"
                      f" because:\n• the caption\n\n{BLOCKED_NEXT}", group="needs", key=f"post-held:{post_id}",
                      run="run_stone", replace=True, actions=[b for row in blocked_buttons(db, post) for b in row])
    return next(i for i in notifications.open_items(db) if i["dedupe_key"] == f"post-held:{post_id}")


def _handler(coordinator, db):
    """control's movepost branch: the action's words, then the episode's Posting page."""
    from src.posting_view import posting_episode

    def handle(command, args):
        assert command == "movepost", command
        ref, _, revision = args.partition(":")
        result = coordinator.move_post(int(ref), revision=revision)
        text, buttons = posting_episode(db, "run_stone")
        return f"{result}\n\n{text}", buttons
    return handle


def _drawn(fake) -> str:
    return "\n".join(str(d.get("text") or d.get("caption") or "") for _m, d in fake.calls)


def test_book_again_refused_from_its_item_names_assets_as_the_operator_knows_them_and_keeps_the_item(
        stone, monkeypatch):
    db, run_dir = stone
    coordinator, reel = item4._blocked_reel(db, run_dir, monkeypatch)
    path = "C:/Users/op/relic/output/run_stone/carousel/carousel_slide_03.jpg"

    def still_held(*_a, **_k):
        raise ReleaseBlocked(f"Not posted: the photo credit of {path} is missing, as in 02_commons.jpg")
    monkeypatch.setattr(coordinator.publisher, "build_envelope", still_held)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    item = _not_posted_item(db, bot, reel)
    again = next(a for a in item["actions"] if a["text"].startswith("⏭ Book again"))
    assert len(again["text"]) <= 28                                                     # the label cap
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(again)}", _handler(coordinator, db))
    assert [p["status"] for p in db.list_scheduled_posts(("blocked",)) if p["id"] == reel] == ["blocked"]
    drawn = _drawn(fake)
    assert "Not booked again" in drawn
    assert asset_names.leaks(drawn) == [], asset_names.leaks(drawn)                     # no file, no host path
    assert "carousel slide 3" in drawn
    now = notifications.get(db, item["id"])
    assert now["state"] == notifications.OPEN                                          # not booked: still needs you
    assert "Not booked again" in str(now.get("note") or "")


def test_book_again_done_from_its_item_closes_it_and_says_the_new_slot(stone, monkeypatch):
    db, run_dir = stone
    coordinator, reel = item4._blocked_reel(db, run_dir, monkeypatch)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    item = _not_posted_item(db, bot, reel)
    again = next(a for a in item["actions"] if a["text"].startswith("⏭ Book again"))
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(again)}", _handler(coordinator, db))
    booked = next(p for p in db.list_scheduled_posts(("pending",), run_id="run_stone") if p["kind"] == "reel")
    assert booked["id"] == reel
    toasts = [d.get("text", "") for m, d in fake.calls if m == "answerCallbackQuery"]
    assert any("booked again for" in t for t in toasts), toasts
    assert asset_names.leaks(_drawn(fake) + "\n".join(toasts)) == []
    assert notifications.get(db, item["id"])["state"] != notifications.OPEN
