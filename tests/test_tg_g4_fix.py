"""TG-G4 fix round: every S1 of the independent review, driven through the bot's own dispatch (callbacks and typed
replies through TelegramApprovalBot._process_update into the real command handler), with the persisted ledgers
asserted. The Telegram wire is a fake that keeps messages and their keyboards; nothing calls Telegram."""
import html
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import config, control
from src.credits import load_credits
from src.telegram_images import topic_ref

PHOTOS = 9   # config.MIN_SCENE_IMAGES: an approvable set


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _jpeg(shade):
    import io

    from PIL import Image
    stream = io.BytesIO()
    Image.new("RGB", (64, 48), (shade, 90, 120)).save(stream, "JPEG")
    return stream.getvalue()


def _verdict(**override):
    return {"shows_topic": "yes", "usable": True, "safe": True, "quality": 4, "depiction": "original",
            "reason": "the site itself", **override}


def _pool(directory, *, reviewed=False, verdict=None, extra=None):
    directory.mkdir(parents=True, exist_ok=True)
    images = []
    for n in range(1, PHOTOS + 1):
        (directory / f"{n:02d}_commons.jpg").write_bytes(_jpeg(n * 20))
        images.append({"file": f"{n:02d}_commons.jpg", "title": f"Photo {n}", "license": "CC0",
                       "source_url": f"https://example.org/{n}", "vision_review": verdict or _verdict()})
    record = {"reviewed": reviewed, "images": images, **(extra or {})}
    (directory / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    return record


class SyncPool:
    """The bot's background workers run the job at once, so its screen is drawn before the test reads it."""
    def submit(self, fn, *args, **kwargs):
        fn(*args, **kwargs)


def _bot(db, monkeypatch, assets, tmp_path):
    from src.image_upload import ImageUpload
    from tests.test_ui01b_dashboard_in_place import make_bot
    bot, wire = make_bot(db, monkeypatch)

    def api(method, timeout=30, **kw):   # an edited photo panel answers with its photo, as Telegram does
        result = wire(method, timeout, **kw)
        if method == "editMessageMedia":
            return {"message_id": result["message_id"], "photo": [{"file_id": "sheet"}]}
        return result
    monkeypatch.setattr(bot, "_api", api)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    monkeypatch.setattr(bot, "_pages", lambda: SyncPool())
    wizard = ImageUpload(db, tmp_path / "uploads", assets)
    monkeypatch.setattr(bot, "image_wizard", lambda: wizard)
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo, assets_dir=assets)
    return bot, wire, wizard, handle


def _tap(bot, handle, panel, data):
    bot._process_update({"callback_query": {"id": f"tap-{data}", "data": data, "from": {"id": 7},
                                            "message": {"message_id": panel, "chat": {"id": 100}}}}, handle)


_TYPED = iter(range(5000, 9000))


def _type(bot, handle, text):
    bot._process_update({"message": {"message_id": next(_TYPED), "text": text, "chat": {"id": 100},
                                     "from": {"id": 7}}}, handle)


def _keyboard(wire, panel):
    markup = wire.messages[panel].get("reply_markup") or "{}"
    rows = json.loads(markup).get("inline_keyboard", [])
    return [b.get("callback_data") for row in rows for b in row if b.get("callback_data")]


def _renumbered(db):
    """Row 3's bank ID becomes "1": the number a person types for row 1 (TG-G4 review S1-1's fixture)."""
    first, _, third = db.list_all_topics()
    with db._conn() as conn:
        conn.execute("UPDATE topics SET id='1' WHERE id=?", (third["id"],))
    assert [t["id"] for t in db.list_all_topics()][2] == "1"
    return first


# ---------------------------------------------------------------- S1-1 and S2-4: one set from upload to approval
def test_s1_1_upload_review_and_approve_reach_the_topic_shown_never_row_one(db, tmp_path, monkeypatch):
    from tests.test_operator_jobs_upload import image_bytes
    first = _renumbered(db)
    assets = tmp_path / "assets"
    for folder in (assets / first["id"], assets / "1"):   # identical pools: the sheet digest cannot tell them apart
        _pool(folder)
    row_one_before = (assets / first["id"] / "credits.json").read_bytes()
    bot, wire, wizard, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "Topic 3"}
    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    db.set_setting("telegram_dashboard_id", "42")

    _tap(bot, handle, 42, "upload:t:1")
    state = wizard.load("100", "7")
    assert state["topic"] == "1"
    wizard.file("100", "7", image_bytes(), state["id"])
    for answer in ("https://example.org/photo", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
        wizard.answer("100", "7", answer)
    _type(bot, handle, "Fixture author")   # the final wizard reply, through the bot's message dispatch
    assert len(load_credits(assets / "1")["images"]) == PHOTOS + 1
    page = next(c for c in _keyboard(wire, 42) if c.startswith("v2.pics:"))

    _tap(bot, handle, 42, page)             # the receipt's button opens the topic's pictures in the panel
    approve = next(c for c in _keyboard(wire, 42) if c.startswith("v2.use:"))
    assert "Topic 3" in wire.messages[42]["rich_message"]
    _tap(bot, handle, 42, approve)

    assert load_credits(assets / "1")["reviewed"] is True
    assert (assets / first["id"] / "credits.json").read_bytes() == row_one_before
    assert load_credits(assets / first["id"])["reviewed"] is False


def test_s1_1_a_sheet_from_before_stable_ids_approves_nothing(db, tmp_path, monkeypatch):
    from src.telegram_images import review_digest
    first = _renumbered(db)
    assets = tmp_path / "assets"
    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    for folder in (assets / first["id"], assets / "1"):
        _pool(folder)
    before = {name: (assets / name / "credits.json").read_bytes() for name in (first["id"], "1")}
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "old sheet"}
    db.set_setting("telegram_dashboard_id", "42")
    _tap(bot, handle, 42, f"imgok:1@{review_digest(assets / '1')}")   # an old sheet's Approve for the bank ID "1"
    assert "Nothing was approved" in wire.messages[42]["rich_message"]
    assert {name: (assets / name / "credits.json").read_bytes() for name in before} == before


@contextmanager
def _lock_then_produce(db, topic_id):
    """The image lock is granted, and the topic starts producing while it was awaited."""
    db.create_run("racing_run", topic_id)
    db.update_run("racing_run", "producing")
    yield True


def test_s2_4_the_in_lock_lookup_refuses_a_topic_that_started_producing(db, tmp_path, monkeypatch):
    """The producing state changes between the two lookups: the one made inside the lock decides, for the same
    topic (reverting it to a row lookup of "1" checked row 1, which is not producing, and saved the photo)."""
    from src import telegram_images
    from tests.test_operator_jobs_upload import image_bytes
    first = _renumbered(db)
    assets = tmp_path / "assets"
    _pool(assets / "1")
    before = (assets / "1" / "credits.json").read_bytes()
    bot, wire, wizard, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "Topic 3"}
    _tap(bot, handle, 42, "upload:t:1")
    state = wizard.load("100", "7")
    wizard.file("100", "7", image_bytes(), state["id"])
    for answer in ("https://example.org/photo", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
        wizard.answer("100", "7", answer)
    monkeypatch.setattr(telegram_images, "exclusive", lambda path, name: _lock_then_produce(db, "1"))
    _type(bot, handle, "Fixture author")
    assert "producing" in wire.messages[42]["text"]
    assert (assets / "1" / "credits.json").read_bytes() == before
    assert sorted(p.name for p in (assets / "1").glob("telegram_*")) == []
    assert not (assets / first["id"]).exists()


def test_s2_4_fetch_rechecks_the_same_topic_inside_the_lock(db, tmp_path, monkeypatch):
    from scripts import fetch_commons_images
    from src import telegram_images, topic_store
    _renumbered(db)
    assets = tmp_path / "assets"
    fetched = []
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {"1": {"queries": ["fixture"]}})
    monkeypatch.setattr(fetch_commons_images, "fetch_topic", lambda *a, **k: fetched.append(a) or 0)
    monkeypatch.setattr(telegram_images, "exclusive", lambda path, name: _lock_then_produce(db, "1"))
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "Topic 3"}
    _tap(bot, handle, 42, "fetchimages:t:1")
    assert fetched == [] and "producing" in wire.messages[42]["text"]


# ---------------------------------------------------------------- S1-2: a damaged decision never clears photos
@pytest.mark.parametrize("damage", [
    {"verdict": _verdict(usable="false")}, {"verdict": _verdict(safe="false")},
    {"verdict": _verdict(shows_topic="maybe")}, {"verdict": _verdict(duplicate_of="3")},
])
def test_s1_2_a_malformed_review_flag_is_not_read_as_cleared(db, tmp_path, monkeypatch, damage):
    from src import asset_pipeline, topic_intake
    damaged, healthy, _ = db.list_all_topics()
    assets = tmp_path / "assets"
    _pool(assets / damaged["id"], reviewed=True, **damage)
    _pool(assets / healthy["id"], reviewed=True)
    before = (assets / damaged["id"] / "credits.json").read_bytes()
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    wire.messages[42] = {"text": "dashboard"}
    _tap(bot, handle, 42, "cimages:")
    hub = wire.messages[42]["text"]
    assert "Topic 1 · its record cannot be read" in hub and "Topic 2" not in hub   # the healthy one needs nothing
    assert topic_intake.pictures(damaged["id"], assets).kind == topic_intake.UNREADABLE
    assert topic_intake.pictures(healthy["id"], assets).ready
    # Selection passes over the damaged set and still reaches its healthy sibling.
    monkeypatch.setattr(asset_pipeline, "ensure_pool",
                        lambda topic, assets_dir=None, beats=None: asset_pipeline.pool_ready(topic["id"], assets_dir))
    skipped = []
    assert asset_pipeline.first_ready([damaged, healthy], assets, skipped)["id"] == healthy["id"]
    assert skipped and skipped[0][0]["id"] == damaged["id"] and "unreadable" in skipped[0][1]
    assert (assets / damaged["id"] / "credits.json").read_bytes() == before


def test_s1_2_a_string_review_state_and_keep_mark_are_unreadable_not_true(tmp_path):
    from src import topic_intake
    from src.image_review import readiness, tier
    folder = tmp_path / "set"
    record = _pool(folder, verdict=_verdict(usable=False))
    record["reviewed"] = "false"
    for image in record["images"]:
        image["operator_keep"] = "yes"
    (folder / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        load_credits(folder)
    assert topic_intake.pictures("set", tmp_path).kind == topic_intake.UNREADABLE
    assert {tier(image) for image in record["images"]} == {"weak"}
    assert readiness([], "false", need=0)["ready"] is False


def test_s1_2_supported_legacy_shapes_stay_readable(tmp_path):
    folder = tmp_path / "legacy"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(_jpeg(1))
    (folder / "b.jpg").write_bytes(_jpeg(2))
    (folder / "credits.json").write_text(json.dumps([
        {"file": "a.jpg", "vision_review": {"reason": "no verdict returned", "kept": False}},
        {"file": "b.jpg", "vision_review": {"shows_topic": "yes", "reason": "older verdict"}}]), encoding="utf-8")
    from src.image_review import tier
    record = load_credits(folder)
    assert record["reviewed"] is False and [tier(i) for i in record["images"]] == ["unchecked", "weak"]


# ---------------------------------------------------------------- S1-3: a drop checks before it deletes
@pytest.mark.parametrize("history", [None, "earlier", {"file": "x.jpg"}])
def test_s1_3_drop_with_damaged_history_deletes_nothing(db, tmp_path, monkeypatch, history):
    topic = db.list_all_topics()[0]
    assets = tmp_path / "assets"
    _pool(assets / topic["id"], extra={"rejected_by_review": history})
    folder = assets / topic["id"]
    files_before = sorted(p.name for p in folder.glob("*.jpg"))
    ledger_before = (folder / "credits.json").read_bytes()
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    # a copied command (its sheet was drawn before the record was damaged): refused, and nothing is touched
    _type(bot, handle, f"/photos t:{topic['id']} drop @{'0' * 32} 2")
    assert any("rejection history" in str(m.get("text", "")) for m in wire.messages.values())   # refused, said why
    assert sorted(p.name for p in folder.glob("*.jpg")) == files_before
    assert (folder / "credits.json").read_bytes() == ledger_before


def test_s1_3_drop_keeps_files_and_ledger_in_step(db, tmp_path, monkeypatch):
    topic = db.list_all_topics()[0]
    assets = tmp_path / "assets"
    _pool(assets / topic["id"])
    folder = assets / topic["id"]
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    from src.telegram_images import review_digest
    _type(bot, handle, f"/photos t:{topic['id']} drop @{review_digest(folder)} 2")
    record = json.loads((folder / "credits.json").read_text(encoding="utf-8"))
    listed = {image["file"] for image in record["images"]}
    on_disk = {p.name for p in folder.glob("*_commons.jpg")}
    assert len(listed) == PHOTOS - 1 and listed == on_disk
    every = {f"{n:02d}_commons.jpg" for n in range(1, PHOTOS + 1)}
    assert [r["file"] for r in record["rejected_by_review"]] == sorted(every - listed)


def test_s1_3_a_failed_ledger_write_deletes_no_photo(db, tmp_path, monkeypatch):
    from src import credits
    topic = db.list_all_topics()[0]
    folder = tmp_path / "assets" / topic["id"]
    _pool(folder)

    def refuse(*args):
        raise OSError("disk full")
    from src.telegram_images import review_digest
    revision = review_digest(folder)
    monkeypatch.setattr(credits, "save_credits", refuse)
    with pytest.raises(OSError):
        credits.drop_images(folder, [2], revision)
    assert len(list(folder.glob("*_commons.jpg"))) == PHOTOS


# ---------------------------------------------------------------- S1-4: damaged timings never cost an upload
def test_s1_4_a_completed_upload_keeps_its_receipt_beside_damaged_timings(db, tmp_path, monkeypatch):
    import main
    from src import stage_timer
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "timings.json").write_text("[null]", encoding="utf-8")
    receipt = {"status": "published", "post_id": "receipt-1"}
    uploads = []
    coordinator = SimpleNamespace(db=db)
    result = main.PipelineCoordinator._timed_upload(
        coordinator, {"run_id": "run", "master_video_path": str(run_dir / "master.mp4")},
        lambda: uploads.append(1) or receipt)
    assert result == receipt and uploads == [1]
    rows = json.loads((run_dir / "timings.json").read_text(encoding="utf-8"))
    assert rows[0] is None and rows[1]["stage"] == "upload"   # the damaged row is kept; the new one is written
    # A budget check that fails for any other reason never replaces the receipt either.
    monkeypatch.setattr(stage_timer, "budgets", lambda: (_ for _ in ()).throw(AttributeError("broken policy")))
    assert main.PipelineCoordinator._timed_upload(
        coordinator, {"run_id": "run", "master_video_path": str(run_dir / "master.mp4")}, lambda: receipt) == receipt


def test_s1_4_digest_and_dashboard_read_damaged_timings(db, tmp_path, monkeypatch):
    from src import stage_timer
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    for run, data in (("good", [{"stage": "script_and_fact_check", "seconds": 120, "at": "2026-11-01T10:00:00Z"}]),
                      ("bad", [None, {"stage": "voiceover", "seconds": "x"}, {"stage": "voiceover", "seconds": 60}])):
        db.create_run(run, db.list_all_topics()[0]["id"])
        (tmp_path / run).mkdir()
        (tmp_path / run / "timings.json").write_text(json.dumps(data), encoding="utf-8")
    since = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    lines = stage_timer.weekly_lines(db, since)
    assert any("Script" in line for line in lines) and any("Voice" in line for line in lines)
    rows, damaged = stage_timer.stage_rows([None, {"stage": "voice", "seconds": 60}, {"stage": "", "seconds": 1}])
    assert [r["stage"] for r in rows] == ["voice"] and damaged == 2
    bot, wire, _, handle = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    wire.messages[42] = {"text": "x"}
    _tap(bot, handle, 42, "v2.figures:")
    assert "Timing data unreadable" in wire.messages[42]["text"]


# ---------------------------------------------------------------- S1-5: an unreadable booking, said the same way
# everywhere. Lander ruling Q3 (TG-G4 integration): it holds only its own Reel; the card, the booking and the gate
# agree that a healthy slot books, the damaged Reel stays held and a deploy waits.
def _unreadable_booking(db, due="not-a-date"):
    topic = db.list_all_topics()[0]
    db.create_run("booked", topic["id"])
    booking = db.add_scheduled_post("booked", "reel", datetime.now(UTC).isoformat(), [], status="pending")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id=?", (due, booking))
    return topic


@pytest.mark.parametrize("due", ["not-a-date", "9999-12-31T23:00:00+00:00", None])
def test_s1_5_card_booking_and_release_gate_agree_on_a_hold(db, tmp_path, monkeypatch, due):
    import main
    from scripts import release_gate
    from src import publishable
    from tests.telegram_stand_in import when_words
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    _unreadable_booking(db, due)
    other = db.list_all_topics()[1]
    forecast = publishable.schedule(db, posting="slot", topic_id=other["id"], run_id="next")
    assert forecast["posting"] == "slot" and forecast["slot"] and "scheduling_hold" not in forecast
    line = when_words(forecast)
    assert "Goes out" in line and "unreadable time" in line and "as soon as you approve" not in line
    assert main.PipelineCoordinator._booked_reel_days(SimpleNamespace(db=db)) == set()
    reasons = release_gate.check(str(db.db_path))
    assert any("unreadable time" in r for r in reasons)


def test_s1_5_readable_bookings_keep_their_slots_and_the_gate_idle(db, monkeypatch):
    from scripts import release_gate
    from src import publishable
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    topic = db.list_all_topics()[0]
    db.create_run("booked", topic["id"])
    db.add_scheduled_post("booked", "reel", (datetime.now(UTC) + timedelta(days=3)).isoformat(), [], status="pending")
    forecast = publishable.schedule(db, posting="slot", topic_id=db.list_all_topics()[1]["id"], run_id="next")
    assert forecast["slot"] and "scheduling_hold" not in forecast
    assert not any("post" in r for r in release_gate.check(str(db.db_path)))


# ---------------------------------------------------------------- S2-1: Slots, Status and Episode keep every booking
@pytest.mark.parametrize("status", ["pending", "posting", "unknown"])
def test_s2_1_an_active_carousel_without_a_time_is_listed_and_its_slot_not_free(db, tmp_path, status):
    topic = db.list_all_topics()[0]
    db.create_run("car", topic["id"])
    booking = db.add_scheduled_post("car", "carousel", None, [], status="waiting")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status=? WHERE id=?", (status, booking))
    text, _ = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)("cslots", "")
    label = html.escape(db.run_label("car"))
    assert any("Carousel" in line and label in line and "Booking time unknown" in line for line in text.splitlines())
    assert "🖼 Carousel" in text and "no readable booking" in text


def test_s2_1_status_and_episode_name_an_unreadable_time(db, tmp_path):
    from src.posting_view import posting_episode
    _unreadable_booking(db)
    status = control.status_text(db, None, None)
    assert "time unreadable" in status
    text, _ = posting_episode(db, "booked")
    assert "Goes out: time unreadable" in text


def test_s2_1_a_maximum_year_reel_does_not_overflow_the_carousel_forecast(db, tmp_path):
    topic = db.list_all_topics()[0]
    db.create_run("far", topic["id"])
    db.add_scheduled_post("far", "reel", "9999-12-31T23:00:00+00:00", [], status="pending")
    db.add_scheduled_post("far", "carousel", None, [], status="waiting")
    text, rows = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)("cslots", "")
    assert "Booking time unreadable" in text and rows


# ---------------------------------------------------------------- S2-2: Fetch where it can run, one job per topic
def test_s2_2_a_topic_without_a_curated_search_shows_the_hold_and_upload(db, tmp_path, monkeypatch):
    from src import topic_store
    topic = db.list_all_topics()[0]
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
    bot, wire, _, handle = _bot(db, monkeypatch, tmp_path, tmp_path)
    wire.messages[42] = {"text": "Pictures"}
    db.set_setting("telegram_dashboard_id", "42")
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {})
    _tap(bot, handle, 42, f"v2.pics:{topic_ref(topic['id'])}")
    actions = _keyboard(wire, 42)
    assert "No curated photo search" in wire.messages[42]["rich_message"]
    assert f"upload:{topic_ref(topic['id'])}" in actions and not any(a.startswith("fetchimages:") for a in actions)
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {topic["id"]: {"queries": ["q"]}})
    _tap(bot, handle, 42, f"v2.pics:{topic_ref(topic['id'])}")
    assert f"fetchimages:{topic_ref(topic['id'])}" in _keyboard(wire, 42)


def test_s2_2_typed_and_tapped_fetch_are_one_job(db, tmp_path, monkeypatch):
    from tests.test_ui01b_dashboard_in_place import make_bot
    bot, _ = make_bot(db, monkeypatch)
    queued = []
    monkeypatch.setattr(bot, "_background", lambda: SimpleNamespace(submit=queued.append))
    topic = db.list_all_topics()[0]
    def handle(*args):   # the jobs are only queued
        return None
    bot._run_command(handle, "fetchimages", "1")   # typed: /photos 1 fetch
    with pytest.raises(ValueError, match="already running"):   # the button for the same topic, while it runs
        bot._run_panel_command(handle, "fetchimages", f"t:{topic['id']}", 42, False, 0)
    assert len(queued) == 1


# ---------------------------------------------------------------- S2-3: a digest Telegram cannot carry
def test_s2_3_an_unpaired_surrogate_never_disables_the_dashboard(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)   # the digest line is drawn there
    at = datetime.now(UTC)
    db.set_setting(control.DIGEST_KEY, json.dumps({"at": at.isoformat(), "text": "body", "label": "\ud800"}))
    dashboard, buttons = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    from src.local_time import show
    assert f"digest is ready ({show(at, '%a %d %b')})" in dashboard
    dashboard.encode("utf-8")
    db.set_setting(control.DIGEST_KEY, json.dumps({"at": at.isoformat(), "text": "bad \ud800 body"}))
    dashboard, _ = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "Saved text unreadable" in dashboard
    # rc102: the digest is drawn live and reads no saved text; what it does read from saved JSON may be as damaged
    from src import improve
    improve.ensure_schema(db)
    with db._conn() as conn:
        conn.execute("INSERT INTO proposals (id, klass, tier, title, change_json, status, created_at) VALUES "
                     "('p1', 'script.poll', 'prompt', 't', ?, 'ready', '2026-12-28')",
                     (json.dumps({"rule": "Never say \ud800 twice."}),))
    text, rows = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)("cdigest", "")
    assert text.startswith("📰 <b>Digest</b>") and "Never say ? twice." in text
    json.dumps([text, rows], ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------- S3: one booking parser, narrow photo errors
def test_s3_one_booking_parser_tells_unknown_from_unreadable():
    from src import post_schedule, posting_view
    assert post_schedule.booking_time(None) is None and post_schedule.booking_time("") is None
    assert post_schedule.booking_time("2026-12-01T17:00:00").tzinfo is not None
    for bad in ("x", "9999-12-31T23:59:00+00:00", 5):
        with pytest.raises(ValueError):
            post_schedule.booking_time(bad)
    assert not hasattr(posting_view, "_dt")
    assert control._when("x") == "time unreadable" and control._when(None) == ""


def test_s3_a_rendering_bug_is_not_reported_as_damaged_photo_data(db, tmp_path, monkeypatch):
    topic = db.list_all_topics()[0]
    _pool(tmp_path / topic["id"])

    def broken(*args, **kwargs):
        raise KeyError("a bug, not damaged data")
    monkeypatch.setattr(control, "picture_line", broken)
    with pytest.raises(KeyError):
        control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)("cimages", "")
    assert Path(tmp_path / topic["id"] / "credits.json").is_file()
