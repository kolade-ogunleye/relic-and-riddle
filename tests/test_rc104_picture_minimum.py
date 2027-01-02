"""January 1. A nine-photo set was offered again after an eleven-shot plan ran short."""

import pytest
from test_rc93_pictures import caption, shown
from test_rc93_pictures import clean_chat as clean_chat, page as page, topic as topic

from src import control, queue_page, scene_planner, telegram_images, topic_intake
from src.credits import load_credits, save_credits


@pytest.mark.parametrize("checked,fresh", [(7, 2), (8, 1), (9, 1)])
def test_pending_pictures_are_selected_but_not_counted_as_checked(page, topic, checked, fresh):
    from test_rc93_pictures import answers, rows, tap

    bot, fake, ref = page
    folder = topic[1]
    data = load_credits(folder)
    data["images"] = data["images"][:checked + fresh]
    for pic in data["images"][checked:]:
        pic.pop("vision_review")
    save_credits(folder, data)
    assert bot.pictures.open(ref)
    total = checked + fresh
    text = caption(fake, shown(bot, fake))
    summary = f"{total} selected · {checked} usable · {fresh} awaiting checks"
    assert summary in text and f"{total} used" not in text
    take = next(b["callback_data"] for b in rows(bot, fake) if b["callback_data"].startswith("v2.use:"))
    tap(bot, take)
    assert answers(fake)[-1] == f"{total} selected · {fresh} awaiting checks."
    text = caption(fake, shown(bot, fake))
    assert summary in text and "In use" not in text and "next video of this topic takes them" not in text
    assert "⏳" not in text
    assert any(b["text"] == f"{fresh} awaiting checks" for b in rows(bot, fake))
    saved = load_credits(folder)
    assert saved["reviewed"] and sum("vision_review" in row for row in saved["images"]) == checked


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


@pytest.mark.parametrize("place", ["current", "spare", "dropped", "operator_off"])
def test_retired_licence_is_visible_even_outside_the_active_set(topic, place):
    from src import picture_card, picture_set

    _, folder = topic
    data = load_credits(folder)
    row = data["images"][0]
    row.update(license="CC BY-SA 4.0", license_url="https://creativecommons.org/licenses/by-sa/4.0/",
               attribution_required=True)
    if place == "spare":
        row["vision_review"]["usable"] = False
    if place in ("dropped", "operator_off"):
        data["rejected_by_review"] = [data["images"].pop(0)]
        if place == "operator_off":
            row.update(operator_off=True, operator_place=0)
    save_credits(folder, data)
    offered = picture_set.pictures(folder)
    p = next(p for p in offered if p.path.name == row["file"])
    assert p.state == "barred" and "share-alike" in p.why
    button = picture_card.PictureCard._switch_button("topic", p)
    assert "licence not used" in button["text"] and button["callback_data"] == "v2.off:topic"


@pytest.mark.parametrize("dropped", [False, True])
def test_mixed_keep_refuses_the_number_before_changing_any_photo(topic, dropped):
    from src import picture_set

    _, folder = topic
    data = load_credits(folder)
    item = data["images"][1]
    item.update(license="CC BY-SA 4.0", attribution_required=True)
    if dropped:
        data["rejected_by_review"] = [data["images"].pop(1)]
    save_credits(folder, data)
    before = load_credits(folder)
    chosen = {p.path.name: p.number for p in picture_set.pictures(folder)}
    n = chosen[item["file"]]
    with pytest.raises(ValueError, match=rf"Picture {n} .*share-alike"):
        picture_set.switch_on(folder, [chosen["01_commons.jpg"], n], telegram_images.review_digest(folder))
    assert load_credits(folder) == before


def test_unused_but_unsuitable_photos_are_a_different_problem_from_a_short_pool(db, page, topic):
    t, folder = topic
    bot, fake, ref = page
    db.create_run("missing-star", t["id"])
    error = scene_planner.coverage_refusal(
        {"problems": ["a photo shown again: beat 10 repeats beat 1"]},
        {"unshown": [{"hold_refused": "views", "line": "The fallen star <b>and the torn gold</b>",
                       "stand_in_refusals": {"detail": 1, "names": 1}}]},
    )
    db.update_run("missing-star", "failed", error="MissingAssetsError: " + error)
    db.record_topic_status(t["id"], "failed")
    bot.pictures.open(ref)
    for text in (caption(fake, shown(bot, fake)), queue_page.topic_page(db, folder.parent, ref, None)[0]):
        assert "shot 10 repeated shot 1" in text and "unused pictures" in text
        assert "fallen star" not in text and "distinct photos available" not in text
    db.create_run("later", t["id"])
    assert not telegram_images.last_picture_shortage(db, t["id"])


@pytest.mark.parametrize("pair", ["beat 10 repeats beat 10", "beat 1 repeats beat 2",
                                  "beat <b>10</b> repeats beat 1", "beat 10 repeats beat 1a"])
def test_weak_or_malformed_repeat_evidence_does_not_invent_a_shortage(db, pair):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("unknown", tid)
    error = f"MissingAssetsError: Reel photo coverage: a photo shown again: {pair}. " \
            "Unused photos of the topic are left, but none may stand in for its lines: test. What to do: retry."
    db.update_run("unknown", "failed", error=error)
    assert not telegram_images.last_picture_shortage(db, tid)


@pytest.mark.parametrize("problems", [
    "beat 7 repeats beat 6; a photograph on screen over 6 s: beats 6-7 9.0 s",
    "beat 7 repeats beat 6, beat 9 repeats beat 5",
    "beat 7 repeats beat 6",
])
@pytest.mark.parametrize("unused", [False, True])
def test_first_verified_pair_is_useful_even_for_a_mixed_failure(db, problems, unused):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("mixed", tid)
    extra = (". Unused photos of the topic are left, but none may stand in for "
             "“<b>caption</b>. The photo set is too thin (1 distinct photos for 2 photo beats)”") if unused else ""
    error = f"MissingAssetsError: Reel photo coverage: a photo shown again: {problems}{extra}. What to do: add photos"
    db.update_run("mixed", "failed", error=error)
    warning = telegram_images.last_picture_shortage(db, tid)
    assert "shot 7 repeated shot 6" in warning
    assert ("unused pictures" in warning) == unused
    assert all(word not in warning for word in ("caption", "beats", "1 distinct", "shot 9"))


@pytest.mark.parametrize("action,suffix", [
    ("v2.pic", ""), ("v2.pic", ":use"), ("v2.pic", ":old"), ("v2.say", ""), ("v2.say", ":on"),
])
def test_a_stale_licence_label_cannot_toggle_a_corrected_picture(page, topic, action, suffix):
    from test_rc93_pictures import tap
    from src import picture_set

    bot, _, ref = page
    _, folder = topic
    good = load_credits(folder)
    original = good["images"][0]["file"]
    bad = load_credits(folder)
    bad["images"][0].update(license="CC BY-SA 4.0", attribution_required=True)
    save_credits(folder, bad)
    before = next(p for p in picture_set.pictures(folder) if p.path.name == original)
    assert before.state == "barred"
    token = before.token
    save_credits(folder, good)
    assert next(p for p in picture_set.pictures(folder) if p.token == token).state == "used"
    corrected = load_credits(folder)
    tap(bot, f"{action}:{ref}:{token}{suffix}")
    assert load_credits(folder) == corrected
    tap(bot, f"v2.pic:{ref}:{token}:off")
    assert next(p for p in picture_set.pictures(folder) if p.token == token).state == "off"
    excluded = load_credits(folder)
    tap(bot, f"{action}:{ref}:{token}{suffix}")
    assert load_credits(folder) == excluded
    tap(bot, f"v2.pic:{ref}:{token}:on")
    assert next(p for p in picture_set.pictures(folder) if p.token == token).state == "used"
