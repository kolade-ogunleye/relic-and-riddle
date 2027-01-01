"""January 1. A nine-photo set was offered again after an eleven-shot plan ran short."""

import pytest
from test_rc93_pictures import caption, shown
from test_rc93_pictures import clean_chat as clean_chat, page as page, topic as topic

from src import control, queue_page, scene_planner, telegram_images, topic_intake
from src.credits import load_credits, save_credits


def stopped(db, tid, key="pearl", available=9, shots=11, **kwargs):
    db.create_run(key, tid, **kwargs)
    reason = scene_planner.coverage_refusal(
        {"problems": ["a photo shown again: beat 4 repeats beat 2"]},
        held={"short": True, "available": available, "still_beats": shots},
    )
    db.update_run(key, "failed", error="MissingAssetsError: " + reason)


def test_last_shortage_is_context_for_a_retry_not_a_new_floor(page, topic, db, monkeypatch):
    bot, fake, ref = page
    t, folder = topic
    data = load_credits(folder)
    data.update(reviewed=True, images=data["images"][:9])
    save_credits(folder, data)
    db.record_topic_status(t["id"], "queued")
    monkeypatch.setattr(control, "render_blocker", lambda *a: "")
    state = topic_intake.Intake(topic_intake.IN, 9, 9)
    monkeypatch.setattr(control, "intakes", lambda *a, **k: {t["id"]: state})
    before, buttons = queue_page.topic_page(db, folder.parent, ref, None)
    assert "minimum of 9 pictures" in before and "final edit may need more" in before
    assert any(b["callback_data"].startswith("v2.make:") for row in buttons for b in row)
    stopped(db, t["id"])
    after, now = queue_page.topic_page(db, folder.parent, ref, None)
    assert "9 distinct photos available for 11 photo shots" in after and buttons == now
    bot.pictures.open(ref)
    text = caption(fake, shown(bot, fake))
    assert "9 used" in text and "9 at minimum" in text and "final edit may need more" in text
    assert "9 distinct photos available for 11 photo shots" in text and "before retrying" in text
    db.record_topic_status(t["id"], "failed")
    parked, _ = queue_page.topic_page(db, folder.parent, ref, None)
    assert "9 distinct photos available for 11 photo shots" in parked
    busy, _ = queue_page.topic_page(db, folder.parent, ref, t["id"])
    assert "last Reel stopped" not in busy


@pytest.mark.parametrize("status", ["producing", "completed", "failed"])
def test_only_the_latest_reel_of_this_topic_counts(db, status):
    a, b = [t["id"] for t in db.list_all_topics()[:2]]
    stopped(db, a)
    stopped(db, b, "another", 10, 14)
    stopped(db, a, "other-format", 15, 24, content_format="documentary")
    assert "9 distinct photos available for 11 photo shots" in telegram_images.last_picture_shortage(db, a)
    db.create_run("newer", a)
    db.update_run("newer", status, error="Provider stopped")
    assert not telegram_images.last_picture_shortage(db, a)
    assert "10 distinct photos available for 14 photo shots" in telegram_images.last_picture_shortage(db, b)


def test_mona_lisa_shortage_names_no_count_or_untrusted_line(db, topic, page):
    t, _ = topic
    bot, fake, ref = page
    db.create_run("mona", t["id"])
    reason = scene_planner.coverage_refusal(
        {"problems": ["a photo shown again: beat 4 repeats beat 2"]},
        {"unshown": [{"hold_refused": "thin", "line": "Heidelberg <b>1503</b>"}]},
    )
    db.update_run("mona", "failed", error="MissingAssetsError: " + reason)
    bot.pictures.open(ref)
    text = caption(fake, shown(bot, fake))
    assert "no unused matching photo" in text
    assert "1503" not in text and "Heidelberg" not in text and "photo shots" not in text


@pytest.mark.parametrize("detail", [
    "9 distinct photos for ? photo beats", "12 distinct photos for 8 photo beats",
    "9 distinct photos for 9 photo beats", "<b>9</b> distinct photos for 12 photo beats",
])
def test_do_not_guess_a_shortage_or_echo_free_text(db, detail):
    tid = db.list_all_topics()[0]["id"]
    stopped(db, tid)
    assert telegram_images.last_picture_shortage(db, tid)
    db.update_run("pearl", "failed", error=f"MissingAssetsError: Reel photo coverage: held. "
                  f"The photo set is too thin ({detail}). What to do: add photos")
    assert not telegram_images.last_picture_shortage(db, tid)
