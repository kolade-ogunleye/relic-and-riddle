"""Damaged persisted records stay identifiable on their own Telegram screens."""
import html
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import config, control, post_schedule
from src.credits import load_credits, save_credits
from src.telegram_ui import HOME_CB


def _handler(db, assets):
    return control.make_command_handler(db, lambda: None, lambda: "", assets_dir=assets)


def _callbacks(rows, *, home=True):
    buttons = [button for row in rows for button in row]
    callbacks = [button["callback_data"] for button in buttons]
    assert all(len(button["text"]) <= 28 for button in buttons)
    assert all(len(data.encode("utf-8")) <= 64 for data in callbacks)
    assert callbacks.count(HOME_CB) == int(home)
    return callbacks


def _tap(handler, callback):
    action, _, target = callback.partition(":")
    return handler(action, target)


def _timings(db, root, name, data):
    db.create_run(name, db.list_all_topics()[0]["id"])
    db.update_run(name, "simulated")
    folder = root / name
    folder.mkdir()
    (folder / "timings.json").write_bytes(data)


def _stages(minutes):
    return [{"stage": "script", "at": "2026-11-01T10:01:00Z", "seconds": 60},
            {"stage": "review_proxy", "at": f"2026-11-01T10:{minutes:02}:00Z", "seconds": 10}]


@pytest.mark.parametrize("bad", [b"[null]", b'{"stages":[]}', b'"a string"', b"{", b"\xff"])
def test_qf181_dashboard_keeps_the_good_run_beside_unreadable_timings(db, tmp_path, monkeypatch, bad):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    _timings(db, tmp_path, "timed", json.dumps(_stages(12)).encode())
    _timings(db, tmp_path, "damaged", bad)
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "median 12 min" in text and "Timing data unreadable in 1 run" in text
    assert "cstat:" in _callbacks(buttons, home=False)


def test_qf181_dashboard_retains_valid_stages_in_a_partly_readable_run(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    start, end = _stages(30)
    mixed = [None, start, {**start, "at": []}, {**start, "seconds": "NaN"},
             {**start, "seconds": -1}, {"stage": {}}, end]
    _timings(db, tmp_path, "partly_timed", json.dumps(mixed).encode())
    _timings(db, tmp_path, "fully_timed", json.dumps(_stages(12)).encode())
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "median 21 min" in text and "Timing data unreadable in 1 run" in text
    assert "cimages:" in _callbacks(buttons, home=False)


@pytest.mark.parametrize("at", ["2026-12-03T04:30:00", "unreadable time", "9999-12-31T00:00:00Z"])
def test_qf181_dashboard_identifies_the_heartbeat_without_losing_navigation(db, tmp_path, at):
    db.set_setting(control.HEARTBEAT_KEY, at)
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "Heartbeat time unreadable" in text and "daemon running" not in text
    assert "cstat:" in _callbacks(buttons, home=False)


@pytest.mark.parametrize("bad", [b"{", b'{"images":{}}', b'{"images":[null]}',
                                 b'{"images":[{"file":"photo.jpg","vision_review":"unchecked"}]}',
                                 b'{"images":[{"file":"photo.jpg","vision_review":"shows_topic"}]}',
                                 b'{"images":[],"reviewed":"false"}'])
def test_qf182_one_bad_photo_set_preserves_the_hub_picker_and_other_topic(db, tmp_path, bad):
    damaged, healthy = db.list_all_topics()[:2]
    for topic, data in ((damaged, bad), (healthy, b'[{"file":"photo.jpg"}]')):
        directory = tmp_path / topic["id"]
        directory.mkdir()
        (directory / "photo.jpg").write_bytes(b"present")
        (directory / "credits.json").write_bytes(data)
    handle = _handler(db, tmp_path)
    text, buttons = handle("cimages", "")
    assert "1 short" in text and "Photo credits unreadable" in text and damaged["title"] in text
    _, picker = _tap(handle, next(c for c in _callbacks(buttons) if c.startswith("imagepick:")))
    choices = _callbacks(picker)
    for topic in (damaged, healthy):
        choice = f"imagehelp:t:{topic['id']}"
        assert choice in choices
        detail, rows = _tap(handle, choice)
        assert topic["title"] in detail
        actions = _callbacks(rows)
        if topic == healthy:
            assert f"review:t:{topic['id']}" in actions
        else:
            assert "Photo credits unreadable" in detail and "imagepick:0" in actions
            assert not any(c.startswith(("review:", "fetchimages:", "upload:")) for c in actions)
    review, rows = handle("reviewpick", "0")
    assert healthy["title"] in review and "Photo credits unreadable" in review
    assert f"imagehelp:t:{damaged['id']}" in _callbacks(rows)
    assert (tmp_path / damaged["id"] / "credits.json").read_bytes() == bad


@pytest.mark.parametrize("key", ["03_topic", "1"])
def test_qf182_empty_bank_topic_opens_its_first_upload_and_fetch_by_stable_id(db, tmp_path, monkeypatch, key):
    from scripts import fetch_commons_images
    from src import image_review, topic_store
    from tests.test_operator_jobs_upload import image_bytes
    from src.image_upload import ImageUpload
    from tests.test_ui01b_dashboard_in_place import make_bot

    topic = db.list_all_topics()[2]
    with db._conn() as conn:
        conn.execute("UPDATE topics SET id=? WHERE id=?", (key, topic["id"]))
    assets = tmp_path / "assets"
    decoy = assets / ("other_" + key)
    decoy.mkdir(parents=True)
    (decoy / "other.jpg").write_bytes(b"other photo")
    save_credits(decoy, {"images": [{"file": "other.jpg"}]})
    handle = _handler(db, assets)
    _, picker = handle("imagepick", "0")
    choice = f"imagehelp:t:{key}"
    assert choice in _callbacks(picker)
    text, buttons = _tap(handle, choice)
    assert topic["title"] in text and "No photos yet" in text and not (assets / key).exists()
    actions = _callbacks(buttons)
    assert not any(c.startswith("review:") for c in actions)

    # Deliver the keyboard's Upload tap through the bot into a real persisted wizard.
    bot, wire = make_bot(db, monkeypatch)
    wizard = ImageUpload(db, tmp_path / "uploads", assets)
    monkeypatch.setattr(bot, "image_wizard", lambda: wizard)
    wire.messages[42] = {"text": text}
    upload = next(c for c in actions if c.startswith("upload:"))
    bot._process_update({"callback_query": {"id": "open-upload", "data": upload, "from": {"id": 7},
                                           "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
    state = wizard.load("100", "7")
    assert state["topic"] == key and state["stage"] == "file"
    assert topic["title"] in wire.messages[42]["text"]

    def finish_upload():
        wizard.file("100", "7", image_bytes(), state["id"])
        for answer in ("https://example.org/photo", "CC BY 4.0",
                       "https://creativecommons.org/licenses/by/4.0/", "Fixture"):
            result = wizard.answer("100", "7", answer)
        assert result["stage"] == "complete" and result["topic"] == key

    if key.isdigit():  # The numeric ID belongs to the third row. Its upload must never go to the first.
        finish_upload()

    def fetch(topic_record, spec, share_alike, assets_dir):
        assert topic_record["id"] == key and assets_dir == assets
        directory = assets_dir / key
        directory.mkdir(exist_ok=True)
        (directory / "first.jpg").write_bytes(image_bytes())
        record = load_credits(directory)
        record["images"].append({"file": "first.jpg"})
        save_credits(directory, record)
        return 1

    monkeypatch.setattr(topic_store, "read_queries", lambda path: {key: {"queries": ["fixture query"]}})
    monkeypatch.setattr(fetch_commons_images, "fetch_topic", fetch)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *args: None)
    receipt, rows = _tap(handle, next(c for c in actions if c.startswith("fetchimages:")))
    assert "1 eligible photo" in receipt and topic["title"] in receipt
    review = f"review:t:{key}"
    assert review in _callbacks(rows) and (assets / key / "first.jpg").is_file()
    if not key.isdigit():
        finish_upload()
    assert topic["title"] in _tap(handle, review)
    assert len(load_credits(assets / key)["images"]) == 2 and len(load_credits(decoy)["images"]) == 1


@pytest.mark.parametrize(("kind", "bad_time"), [("reel", "not-a-date"), ("reel", None),
                                                ("story", ""), ("carousel", "broken")])
def test_qf183_slots_keeps_every_dated_booking_and_names_the_damaged_one(db, tmp_path, kind, bad_time):
    day = datetime.now(UTC).astimezone(post_schedule.tz()).date() + timedelta(days=2)
    due = post_schedule.reel_time(day)
    for index, (run, part) in enumerate((("first", "reel"), ("damaged", kind), ("last", "reel"))):
        db.create_run(run, db.list_all_topics()[index]["id"])
        booking = db.add_scheduled_post(run, part, due.isoformat(), [], status="pending")
        if run == "damaged":
            with db._conn() as conn:
                conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id=?", (bad_time, booking))
    # A readable follower keeps its own slot even when its Reel cannot be placed.
    db.add_scheduled_post("first", "story", post_schedule.story_time(due).isoformat(), [])
    if kind == "reel":
        db.add_scheduled_post("damaged", "story", post_schedule.story_time(due).isoformat(), [])
    handle = _handler(db, tmp_path)
    text, buttons = handle("cslots", "")
    for run in ("first", "last"):
        assert any("🎬 Reel" in line and html.escape(db.run_label(run)) in line for line in text.splitlines())
    damaged_label = html.escape(db.run_label("damaged"))
    assert any(control.POST_NAME[kind] in line and damaged_label in line and "Booking time unreadable" in line
               for line in text.splitlines())
    if kind == "reel":
        assert any("📱 Stories" in line and damaged_label in line for line in text.splitlines())
        assert "Free Reel count unavailable" in text
    nav = _callbacks(buttons)
    assert "cposts:" in nav and "cslots:1" in nav
    _, later = _tap(handle, "cslots:1")
    assert "cslots:0" in _callbacks(later)


def test_qf183_past_damage_keeps_future_free_times(db, tmp_path):
    topic = db.list_all_topics()[0]
    db.create_run("past", topic["id"])
    db.add_scheduled_post("past", "reel", "unreadable", [], status="published")
    text, rows = _handler(db, tmp_path)("cslots", "")
    assert "Booking time unreadable" in text and "free Reel slot" in text and "<b>free</b>" in text
    assert "cposts:" in _callbacks(rows)


def test_qf183_sensitive_carousel_forecast_survives_unplaceable_neighbour(db, tmp_path):
    from src.topic_policy import UNCONFIRMED

    first, other, plain = db.list_all_topics()
    for topic in (first, other, plain):
        db.create_run(topic["id"], topic["id"])
    due = datetime.now(UTC)
    for topic in (first, plain):
        db.add_scheduled_post(topic["id"], "reel", due.isoformat(), [], status="published")
        db.add_scheduled_post(topic["id"], "carousel", None, [], status="waiting")
    db.add_scheduled_post(other["id"], "reel", "damaged", [])
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json=? WHERE id IN (?, ?)",
                     (json.dumps({"sensitivity": ["fixture"]}), first["id"], other["id"]))
    text, rows = _handler(db, tmp_path)("cslots", "")
    assert db.topic_problem(first["id"], due, run_id=first["id"], spacing_only=True) == UNCONFIRMED
    assert "Booking time unreadable" in text
    assert any("Carousel" in line and html.escape(db.run_label(plain["id"])) in line for line in text.splitlines())
    assert "cposts:" in _callbacks(rows)


@pytest.mark.parametrize(("record", "reason"), [
    ({"label": "Today"}, "text"), ({"text": []}, "text"), ({"text": "  "}, "text"),
    ({"text": "body", "at": "not a date"}, "timestamp"),
    ({"text": "body", "at": "2026-12-03T04:30:00"}, "timestamp"),
    ({"at": None, "text": "body"}, "timestamp"), ([], "record"), (b"{", "record"),
])
def test_qf184_damaged_digest_identifies_the_field_and_retains_navigation(db, tmp_path, record, reason):
    if isinstance(record, dict):
        record = {"at": datetime.now(UTC).isoformat(), **record}
    raw = record.decode() if isinstance(record, bytes) else json.dumps(record)
    db.set_setting(control.DIGEST_KEY, raw)
    handle = _handler(db, tmp_path)
    text, buttons = handle("cdigest", "")
    assert "Weekly digest unavailable" in text and f"Saved {reason} unreadable" in text
    assert HOME_CB in _callbacks(buttons)
    dashboard, rows = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "Weekly digest unavailable" in dashboard and "digest is ready" not in dashboard
    assert "cdigest:" in _callbacks(rows, home=False) and control.weekly_digest(db) is None


def test_qf184_valid_digest_survives_a_missing_display_label_and_expires(db, tmp_path):
    from src.local_time import show

    handle = _handler(db, tmp_path)
    saved = "📰 <b>Weekly digest</b>\n3 findings"
    at = datetime.now(UTC)
    db.set_setting(control.DIGEST_KEY, json.dumps({"at": at.isoformat(), "text": saved}))
    dashboard, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert f"digest is ready ({show(at, '%a %d %b')})" in dashboard
    assert "cdigest:" in _callbacks(buttons, home=False)
    text, rows = handle("digest", "")
    assert text == saved and HOME_CB in _callbacks(rows)
    db.set_setting(control.DIGEST_KEY, json.dumps({"at": (at - timedelta(days=8)).isoformat(), "text": saved}))
    text, rows = handle("cdigest", "")
    assert "No digest recorded in the last 7 days" in text and HOME_CB in _callbacks(rows)
