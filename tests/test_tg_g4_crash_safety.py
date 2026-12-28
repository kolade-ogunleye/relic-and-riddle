"""Damaged persisted records stay identifiable on their own Telegram screens."""
import html
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import config, control, post_schedule
from src.credits import load_credits, save_credits
from src.telegram_images import topic_ref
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
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    text = control.status_text(db, None)
    assert "median 12 min" in text and "Timing data unreadable in 1 run" in text
    assert "cstat:" in _callbacks(buttons, home=False)


def test_qf181_dashboard_retains_valid_stages_in_a_partly_readable_run(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    start, end = _stages(30)
    mixed = [None, start, {**start, "at": []}, {**start, "seconds": "NaN"},
             {**start, "seconds": -1}, {"stage": {}}, end]
    _timings(db, tmp_path, "partly_timed", json.dumps(mixed).encode())
    _timings(db, tmp_path, "fully_timed", json.dumps(_stages(12)).encode())
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    text = control.status_text(db, None)
    assert "median 21 min" in text and "Timing data unreadable in 1 run" in text
    assert "cimages:" in _callbacks(buttons, home=False)


@pytest.mark.parametrize("at", ["2026-12-03T04:30:00", "unreadable time", "9999-12-31T00:00:00Z"])
def test_qf181_dashboard_identifies_the_heartbeat_without_losing_navigation(db, tmp_path, at):
    db.set_setting(control.HEARTBEAT_KEY, at)
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    text = control.status_text(db, None)
    assert "Heartbeat time unreadable" in text and "daemon running" not in text
    assert "cstat:" in _callbacks(buttons, home=False)


@pytest.mark.parametrize("bad", [b"{", b'{"images":{}}', b'{"images":[null]}',
                                 b'{"images":[{"file":"photo.jpg","vision_review":"unchecked"}]}',
                                 b'{"images":[{"file":"photo.jpg","vision_review":"shows_topic"}]}',
                                 b'{"images":[],"reviewed":"false"}'])
def test_qf182_one_bad_photo_set_preserves_the_list_and_every_other_topic(db, tmp_path, monkeypatch, bad):
    damaged, healthy = db.list_all_topics()[:2]
    for topic, data in ((damaged, bad), (healthy, b'[{"file":"photo.jpg"}]')):
        directory = tmp_path / topic["id"]
        directory.mkdir()
        (directory / "photo.jpg").write_bytes(b"present")
        (directory / "credits.json").write_bytes(data)
    text, buttons = _handler(db, tmp_path)("cimages", "")
    assert "Topic 1 · its record cannot be read" in text and "Topic 2 · ⛔ 0 of 9" in text
    choices = _callbacks(buttons)
    monkeypatch.setattr("src.config.ASSETS_DIR", tmp_path)
    from tests.test_ui01e_review_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    for topic, said in ((damaged, "cannot be read"), (healthy, "A video needs 9")):
        choice = f"v2.pics:{topic_ref(topic['id'])}"
        assert choice in choices
        bot.pictures.tap({"id": choice, "data": choice})
        shown = json.dumps(fake.messages[int(db.get_setting("telegram_dashboard_id"))], ensure_ascii=False)
        assert topic["title"] in shown and said.lower() in shown.lower()
        assert topic == healthy or not any(c in shown for c in ("v2.use:", "fetchimages:", "upload:"))
    assert (tmp_path / damaged["id"] / "credits.json").read_bytes() == bad


@pytest.mark.parametrize("key", ["03_topic", "1"])
def test_qf182_empty_bank_topic_opens_its_first_upload_and_fetch_by_stable_id(db, tmp_path, monkeypatch, key):
    """Rewritten per the TG-G4 review S2-4: every step goes through the bot's dispatch (the picker and detail taps,
    the Upload tap, the wizard's final typed reply, the topic's page, its Use these, the Fetch tap),
    both sets' ledgers are asserted, and the producing state changes between the lookup made before the image lock
    and the one made inside it."""
    from contextlib import contextmanager

    from scripts import fetch_commons_images
    from src import image_review, telegram_images, topic_store
    from tests.test_operator_jobs_upload import image_bytes
    from tests.test_tg_g4_fix import PHOTOS, _bot, _jpeg, _keyboard, _pool, _tap, _type

    first, _, topic = db.list_all_topics()
    with db._conn() as conn:
        conn.execute("UPDATE topics SET id=? WHERE id=?", (key, topic["id"]))
    assets = tmp_path / "assets"
    _pool(assets / first["id"])   # row 1's own set: "1" typed is row 1, never the bank ID "1"
    decoy = assets / ("other_" + key)
    decoy.mkdir(parents=True)
    (decoy / "other.jpg").write_bytes(b"other photo")
    save_credits(decoy, {"images": [{"file": "other.jpg"}]})
    ledgers = {d: (d / "credits.json").read_bytes() for d in (assets / first["id"], decoy)}
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {key: {"queries": ["fixture query"]}})
    bot, wire, wizard, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "Pictures"}

    monkeypatch.setattr("src.config.ASSETS_DIR", assets)
    db.set_setting("telegram_dashboard_id", "42")
    _tap(bot, handle, 42, "imagepick:0")
    choice = f"v2.pics:{topic_ref(key)}"
    assert choice in _keyboard(wire, 42)
    _tap(bot, handle, 42, choice)
    page = wire.messages[42]["rich_message"]
    assert topic["title"] in page and "No pictures yet" in page
    actions = _keyboard(wire, 42)
    assert not any(c.startswith("v2.use:") for c in actions) and not (assets / key).exists()
    fetch_tap = next(c for c in actions if c.startswith("fetchimages:"))

    def upload(final_lock=None):
        _tap(bot, handle, 42, next(c for c in actions if c.startswith("upload:")))
        state = wizard.load("100", "7")
        assert state["topic"] == key and state["stage"] == "file"
        wizard.file("100", "7", image_bytes(), state["id"])
        for answer in ("https://example.org/photo", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
            wizard.answer("100", "7", answer)
        if final_lock:
            monkeypatch.setattr(telegram_images, "exclusive", final_lock)
        _type(bot, handle, "Fixture")   # the final reply, typed into the chat

    # The topic starts producing after the lookup before the lock and before the one inside it: refused, unchanged.
    @contextmanager
    def lock_then_produce(path, name):
        db.create_run("racing", key)
        db.update_run("racing", "producing")
        yield True
    real_lock = telegram_images.exclusive
    upload(lock_then_produce)
    assert "producing" in wire.messages[42]["text"] and not (assets / key / "credits.json").exists()
    db.update_run("racing", "failed")
    monkeypatch.setattr(telegram_images, "exclusive", real_lock)
    wizard.cancel("100", "7")

    def fetch(topic_record, spec, assets_dir):
        assert topic_record["id"] == key and assets_dir == assets
        directory = assets_dir / key
        directory.mkdir(exist_ok=True)
        for n in range(PHOTOS):
            (directory / f"first_{n}.jpg").write_bytes(_jpeg(20 * n + 20))
        record = load_credits(directory)
        record["images"] += [{"file": f"first_{n}.jpg", "license": "CC0", "title": f"Photo {n}",
                              "source_url": f"https://example.org/{n}", "vision_review": {
                                  "shows_topic": "yes", "usable": True, "safe": True, "reason": "fixture"}}
                             for n in range(PHOTOS)]
        save_credits(directory, record)
        return PHOTOS

    monkeypatch.setattr(fetch_commons_images, "fetch_topic", fetch)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *args: None)
    _tap(bot, handle, 42, fetch_tap)
    assert f"{PHOTOS} eligible photos" in wire.messages[42]["text"] and topic["title"] in wire.messages[42]["text"]
    assert choice in _keyboard(wire, 42)
    upload()
    assert choice in _keyboard(wire, 42)
    _tap(bot, handle, 42, choice)
    approve = next(c for c in _keyboard(wire, 42) if c.startswith("v2.use:"))
    _tap(bot, handle, 42, approve)

    shown = load_credits(assets / key)
    assert shown["reviewed"] is True and len(shown["images"]) == PHOTOS + 1
    assert {d: (d / "credits.json").read_bytes() for d in ledgers} == ledgers   # row 1 and the decoy untouched


@pytest.mark.parametrize(("kind", "bad_time"), [("reel", "not-a-date"), ("reel", None),
                                                ("tiktok", ""), ("carousel", "broken")])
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
    db.add_scheduled_post("first", "tiktok", post_schedule.tiktok_time(due).isoformat(), [])
    if kind == "reel":
        db.add_scheduled_post("damaged", "tiktok", post_schedule.tiktok_time(due).isoformat(), [])
    handle = _handler(db, tmp_path)
    text, buttons = handle("cslots", "")
    for run in ("first", "last"):
        assert any("🎬 Reel" in line and html.escape(db.run_name_within(run, 26)) in line for line in text.splitlines())
    damaged_label = html.escape(db.run_label("damaged"))
    assert any(control.POST_NAME[kind] in line and damaged_label in line and "Booking time unreadable" in line
               for line in text.splitlines())
    if kind == "reel":
        name = html.escape(db.run_name_within("damaged", 26))
        assert any("🎵 TikTok" in line and name in line for line in text.splitlines())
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
    assert "Booking time unreadable" in text and "free Reel time" in text and "<b>free</b>" in text
    assert "cposts:" in _callbacks(rows)


# Mon 7 Dec 2026 10:00 EST. A carousel goes out 48 h to 7 days after its Reel, on a Tue-Thu slot whose hour
# alternates by date (src/post_schedule.py). From a Reel posted on a Tuesday after that week's Thursday slot, the
# carousel's first slot is the next Tuesday, outside the Slots screen's 7 days, and the forecast line this test
# reads is not on the screen; from this Monday it is Wednesday 9 Dec, inside it.
QF183_NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return QF183_NOW.astimezone(tz) if tz else QF183_NOW.astimezone().replace(tzinfo=None)


@pytest.fixture
def frozen_clock(monkeypatch):
    """The Reel's posting time (this module), the bookings' created_at (src.db), the spacing check
    (src.topic_policy) and the Slots screen with its carousel plan (src.posting_view, src.post_schedule) all read
    one fixed instant, so the forecast does not depend on the day and hour the test runs."""
    import sys

    from src import db as db_module
    from src import posting_view, topic_policy
    for module in (sys.modules[__name__], db_module, posting_view, post_schedule, topic_policy, control):
        monkeypatch.setattr(module, "datetime", _FrozenDatetime)
    return QF183_NOW


def test_qf183_sensitive_carousel_forecast_survives_unplaceable_neighbour(db, tmp_path, frozen_clock):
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
    name = html.escape(db.run_name_within(plain["id"], 26))
    assert any("Carousel" in line and name in line for line in text.splitlines())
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
    assert text.startswith("📰 <b>Digest</b>")   # drawn as it stands now: nothing of the saved one is needed
    assert HOME_CB in _callbacks(buttons)
    dashboard, rows = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "Weekly digest unavailable" in dashboard and f"Saved {reason} unreadable" in dashboard
    assert "digest is ready" not in dashboard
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
    assert text.startswith("📰 <b>Digest</b>") and "3 findings" not in text and HOME_CB in _callbacks(rows)
    db.set_setting(control.DIGEST_KEY, json.dumps({"at": (at - timedelta(days=8)).isoformat(), "text": saved}))
    dashboard, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "digest is ready" not in dashboard and "cdigest:" not in _callbacks(buttons, home=False)
