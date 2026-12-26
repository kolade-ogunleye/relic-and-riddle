"""TG-G4 integration round. N1: every Telegram button that carries a topic, a run or a digest fits Telegram's 64-byte
callback_data, for every topic of the shipped bank and a 64-character ID, and each one resolves back to its own topic.
Driven through the bot's own dispatch (TelegramApprovalBot._process_update into the real command handler) against a
fake Telegram that refuses an over-long button as the real one does (BUTTON_DATA_INVALID)."""
import json
from pathlib import Path

import pytest

from src import config, control
from src.credits import load_credits
from src.db import PipelineDatabase
from src.telegram_images import numbered_topic, topic_callback, topic_ref
from tests.test_tg_g4_fix import PHOTOS, _bot, _jpeg, _keyboard, _pool, _tap

BANK = Path(__file__).resolve().parents[1] / "data" / "topics" / "topic_bank.json"
SYNTHETIC = "a" * 30 + "_" + "b" * 33   # 64 characters: longer than any bank ID
EXTRA = [SYNTHETIC, "7", "upload"]       # and a numeric ID (a row number when typed) and a photo verb
UNDO_TOKEN = "1" * 13 + "-" + "f" * 12   # the film and footage Undo tokens' validated shape
LIMIT = 64


def _bank_topics():
    data = json.loads(BANK.read_text(encoding="utf-8"))
    return data["topics"] if isinstance(data, dict) else data


TOPIC_IDS = [t["id"] for t in _bank_topics()] + EXTRA


@pytest.fixture
def bank_db(tmp_path):
    topics = _bank_topics()
    topics += [{**topics[0], "id": tid, "title": f"Extra {n}"} for n, tid in enumerate(EXTRA, 1)]
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": topics}), encoding="utf-8")
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


@pytest.fixture
def short_root():
    import shutil
    import tempfile
    root = Path(tempfile.mkdtemp(prefix="n1"))
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _strict(bot, monkeypatch):
    """Telegram refuses a whole message with any button over 64 bytes; so does this wire."""
    api = bot._api
    seen = []

    def checked(method, timeout=30, **kw):
        markup = (kw.get("data") or {}).get("reply_markup")
        if markup:
            rows = (json.loads(markup) if isinstance(markup, str) else markup).get("inline_keyboard", [])
            for button in (b for row in rows for b in row if b.get("callback_data")):
                data = button["callback_data"]
                seen.append(data)
                if not 1 <= len(data.encode()) <= LIMIT:
                    raise RuntimeError(f"Telegram {method} failed: HTTP 400 Bad Request: BUTTON_DATA_INVALID {data}")
        return api(method, timeout, **kw)
    monkeypatch.setattr(bot, "_api", checked)
    return seen


def _panel(wire):
    """The panel on screen now: a long job moves it to a new message and deletes the old one."""
    return max(k for k in wire.messages if k not in wire.deleted)


def _tap_now(bot, handle, wire, data):
    _tap(bot, handle, _panel(wire), data)
    return _keyboard(wire, _panel(wire))


def _ref(data):
    """The topic a button names: before the "@" of a set, and before the ":" of a page or a picture (rc93's codes)."""
    ref = data.partition(":")[2].split("@")[0].split(" ")[0]
    return ref.partition(":")[0] if data.startswith("v2.") else ref


def _resolves(db, data, topic_id):
    """The topic a button's reference names, as the handlers read it (numbered_topic: token, "t:" or ID)."""
    _, topic = numbered_topic(db.list_all_topics(), _ref(data))
    return topic and topic["id"] == topic_id


@pytest.mark.parametrize("topic_id", TOPIC_IDS)
def test_n1_every_topic_button_fits_64_bytes_and_names_its_own_topic(bank_db, short_root, tmp_path, monkeypatch,
                                                                    topic_id):
    db = bank_db
    assets = short_root   # a 64-character set's lock files stay inside Windows' 260-character path limit
    folder = assets / topic_id
    _pool(folder)
    bot, wire, _, handle = _bot(db, monkeypatch, assets, tmp_path)
    seen = _strict(bot, monkeypatch)
    wire.messages[42] = {"text": "panel"}
    ref = topic_ref(topic_id)

    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    db.set_setting("telegram_dashboard_id", "42")
    page = _tap_now(bot, handle, wire, f"imagehelp:{ref}")   # an earlier release's button: the topic's pictures
    assert any(c.startswith(f"v2.use:{ref}@") for c in page)
    blocks = json.loads(wire.messages[_panel(wire)]["rich_message"])["blocks"]
    switches = [b["callback_data"] for block in blocks for b in block.get("buttons") or []]
    assert len(switches) == 8 and all(c.startswith(f"v2.pic:{ref}:") for c in switches)
    seen += switches
    _tap_now(bot, handle, wire, switches[1])
    assert len(load_credits(folder)["images"]) == PHOTOS - 1
    page = _tap_now(bot, handle, wire, switches[1].removesuffix(":off") + ":on")   # the button that stands there now
    assert len(load_credits(folder)["images"]) == PHOTOS
    _tap_now(bot, handle, wire, next(c for c in page if c.startswith("v2.use:")))
    assert load_credits(folder)["reviewed"] is True        # the set shown, never another row

    with db._conn() as conn:                               # the queue's Make and its number name it
        conn.execute("UPDATE topics SET status=CASE WHEN id=? THEN 'queued' ELSE 'archived' END", (topic_id,))
    queue = _tap_now(bot, handle, wire, "qrefresh:")
    from src.db import QueueEmpty
    try:
        upcoming = db.get_next_topic()
    except QueueEmpty:   # a topic on an editorial hold is never next
        upcoming = None
    if (upcoming or {}).get("id") == topic_id:   # a topic the scheduler would pick next
        assert f"qrender:{ref}" in queue
    assert f"v2.topic:{ref}" in queue
    assert f"v2.out:{ref}" in _tap_now(bot, handle, wire, f"v2.topic:{ref}")
    assert f"v2.back:{ref}" in [c.removesuffix(":1") for c in _tap_now(bot, handle, wire, f"v2.out:{ref}")]
    assert db.get_topic_by_id(topic_id)["status"] != "queued"

    from src.notifications import failure_actions
    run_id = f"run_{topic_id}_1791781280"                 # a run's folder name carries its topic ID
    db.create_run(run_id, topic_id)
    db.update_run(run_id, "failed")
    actions = [a["callback_data"] for a in failure_actions(db, run_id)]
    assert f"requeue:{ref}" in actions
    seen += actions
    _tap_now(bot, handle, wire, f"requeue:{ref}")
    assert db.get_topic_by_id(topic_id)["status"] == "queued"

    # The cover panel of a run in review: variants and Lock name the run by its short key, not its folder.
    review_run = f"run_{topic_id}_1791781281"
    db.create_run(review_run, topic_id)
    out = tmp_path / "output"
    run_dir = out / review_run
    run_dir.mkdir(parents=True)
    for n, name in enumerate(("blueprint", "intrigue", "minimal")):
        (run_dir / f"thumbnail_variant_{'abc'[n]}_{name}.jpg").write_bytes(_jpeg(40 * n + 10))
    (run_dir / "video.mp4").write_bytes(b"x")
    db.update_run(review_run, "pending_approval", master_video_path=run_dir / "video.mp4",
                  script_payload={"title": "Cover fixture", "topic_id": topic_id})
    db.record_approval(review_run, topic_id, message_id=None)
    monkeypatch.setattr(config, "OUTPUT_DIR", out)
    monkeypatch.setattr(control, "OUTPUT_DIR", out, raising=False)
    panel = _tap_now(bot, handle, wire, f"ccov:{db.run_key(review_run)}")
    for letter in "abc":   # each variant button previews in place and keeps the panel's buttons (review F1)
        flip = next(c for c in panel if c.startswith("cov:") and c.endswith(":" + letter))
        before = len(wire.calls)
        panel = _tap_now(bot, handle, wire, flip)
        method, data = next((m, d) for m, d in wire.calls[before:] if m.startswith("editMessage"))
        assert method == "editMessageMedia" and f"Variant {letter.upper()}" in json.loads(data["media"])["caption"]
        assert {c[:4] for c in panel} >= {"cov:", "covl"} and all(len(c.encode()) <= LIMIT for c in panel)
    lock = next(c for c in _tap_now(bot, handle, wire, f"ccov:{db.run_key(review_run)}") if c.startswith("covlock:"))
    _tap_now(bot, handle, wire, lock)
    assert lock.endswith(":b")   # the variant previewed
    assert (run_dir / "thumbnail_cover.jpg").read_bytes() == (run_dir / "thumbnail_variant_b_intrigue.jpg").read_bytes()

    # Film and footage Undo receipts (archive_film.review, the bot's clip upload) are built by topic_callback.
    seen += [topic_callback("filmundo", topic_id, " " + UNDO_TOKEN),
             topic_callback("footundo", topic_id, "@" + UNDO_TOKEN)]

    assert seen and all(1 <= len(c.encode()) <= LIMIT for c in seen), [c for c in seen if len(c.encode()) > LIMIT]
    mine = [c for c in seen if _ref(c) == ref]
    assert {c.split(":")[0] for c in mine} >= {"v2.pics", "v2.pic", "v2.use", "v2.out", "requeue", "filmundo",
                                               "footundo"}
    assert all(_resolves(db, c, topic_id) for c in mine)


def test_n1_topic_tokens_are_unique_across_the_bank_and_never_a_row_number(bank_db):
    topics = bank_db.list_all_topics()
    tokens = [topic_ref(t["id"]) for t in topics]
    assert len(set(tokens)) == len(tokens)
    assert all(len(t) <= 21 and not t.isdecimal() for t in tokens)
    for n, topic in enumerate(topics, 1):
        assert numbered_topic(topics, topic_ref(topic["id"])) == (n, topic)
        assert numbered_topic(topics, "t:" + topic["id"]) == (n, topic)   # the explicit long form still reads


# ---------------------------------------------------------------- N2 and Q3: an unreadable booking time
DAMAGED_TIMES = ["not-a-date", None, "9999-12-31T23:00:00+00:00"]


def _coordinator(db, said):
    from types import SimpleNamespace

    import main
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, False
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    c._alert = lambda text, **item: said.append(text)
    return c


def _booked_episode(db, run_id, topic_id, due):
    """A scheduled episode: its Reel at `due` (stored as it is, however damaged) and its TikTok after it."""
    from datetime import UTC, datetime
    db.create_run(run_id, topic_id)
    db.update_run(run_id, "scheduled", script_payload={"title": run_id})
    reel = db.add_scheduled_post(run_id, "reel", datetime.now(UTC).isoformat(), [], status="pending")
    tiktok = db.add_scheduled_post(run_id, "tiktok", datetime.now(UTC).isoformat(), [], status="pending")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id IN (?, ?)", (due, reel, tiktok))
    return reel


def _days(db, exclude=None):
    from src import post_schedule
    return {post_schedule.booking_time(p["due_at"]).astimezone(post_schedule.tz()).date()
            for p in db.list_scheduled_posts(("pending",)) if p["kind"] == "reel" and p["id"] != exclude}


@pytest.mark.parametrize("due", DAMAGED_TIMES)
def test_n2_change_time_repairs_an_unreadable_booking_through_the_posting_screen(db, tmp_path, monkeypatch, due):
    from datetime import UTC, datetime, timedelta

    from scripts import release_gate
    from src import post_schedule
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    first, second = db.list_all_topics()[:2]
    healthy_at = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    _booked_episode(db, "healthy", second["id"], healthy_at.isoformat())
    reel = _booked_episode(db, "damaged", first["id"], due)
    said = []
    c = _coordinator(db, said)
    bot, wire, _, _ = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo,
                                          assets_dir=tmp_path / "assets", run_actions={"movepost": c.move_post})
    assert any("unreadable time" in r for r in release_gate.check(str(db.db_path)))
    wire.messages[42] = {"text": "Posting"}
    master = tmp_path / "damaged.mp4"
    master.write_bytes(b"video")                                        # a Yes is bound to the bytes it posts
    db.update_run("damaged", "scheduled", master_video_path=master)
    monkeypatch.setattr("src.publisher.attempted_platforms", lambda documentary=False: ["facebook", "instagram"])

    def tap(start):
        _tap(bot, handle, 42, start)
        shown = wire.messages[max(k for k in wire.messages if k not in wire.deleted)]
        markup = shown.get("reply_markup") or {}
        markup = json.loads(markup) if isinstance(markup, str) else markup
        return shown["text"], [b["callback_data"] for row in markup.get("inline_keyboard", []) for b in row]
    _, times = tap(f"v2.time:b{reel}")                                  # the Episode screen's 🕐 Change time
    _, asked = tap(next(t for t in times if t.startswith("v2.timeat:")))
    text, _ = tap(next(t for t in asked if t.startswith("v2.timeok:")))
    assert "Booked: it goes out" in text and "Undo time change" not in str(wire.messages)
    moved = next(p for p in db.list_scheduled_posts(("pending",), run_id="damaged") if p["kind"] == "reel")
    slot = post_schedule.booking_time(moved["due_at"])
    assert slot > datetime.now(UTC) and slot.astimezone(post_schedule.tz()).date() not in _days(db, exclude=reel)
    tiktok = next(p for p in db.list_scheduled_posts(("pending",), run_id="damaged") if p["kind"] == "tiktok")
    assert post_schedule.booking_time(tiktok["due_at"]) == post_schedule.tiktok_time(slot)   # its TikTok moved with it
    assert not post_schedule.unreadable_reels(db.list_scheduled_posts(("pending",)))      # the hold has cleared
    assert not any("unreadable" in r for r in release_gate.check(str(db.db_path)))


@pytest.mark.parametrize("due", DAMAGED_TIMES)
def test_n2_a_due_pass_holds_an_unreadable_booking_once_without_a_crash_log(db, monkeypatch, caplog, due):
    import logging
    from datetime import UTC, datetime

    from src import post_schedule
    first = db.list_all_topics()[0]
    reel = _booked_episode(db, "damaged", first["id"], due)
    said = []
    c = _coordinator(db, said)
    monkeypatch.setattr(c, "_recover_photo_claims", lambda: None, raising=False)
    monkeypatch.setattr(c, "_post_carousel_if_due", lambda now: None, raising=False)
    with caplog.at_level(logging.INFO):
        for _ in range(3):                                   # three passes of the minute loop
            c._post_due(datetime.now(UTC))
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]   # no log.exception each minute
    held = next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == reel)
    assert (held.get("detail") or {}).get("held") == post_schedule.UNREADABLE_BOOKING
    reel_notes = [t for t in said if "Reel not posted yet" in t]
    assert len(reel_notes) == 1 and "Change time or Cancel booking" in reel_notes[0]


@pytest.mark.parametrize("due", DAMAGED_TIMES)
def test_q3_an_unreadable_reel_holds_only_itself_card_booking_and_gate_agree(db, tmp_path, monkeypatch, due):
    from datetime import UTC, datetime

    import main
    from scripts import release_gate
    from src import publishable
    from tests.telegram_stand_in import when_words
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    first, second = db.list_all_topics()[:2]
    _booked_episode(db, "damaged", first["id"], due)
    now = datetime.now(UTC)
    forecast = publishable.schedule(db, now=now, posting="slot", topic_id=second["id"], run_id="next")
    assert forecast["posting"] == "slot" and forecast["slot"] and "scheduling_hold" not in forecast
    line = when_words(forecast)
    assert "Goes out" in line and "Waits for" not in line and "1 booked Reel has an unreadable time" in line
    said = []
    c = _coordinator(db, said)
    days = main.PipelineCoordinator._booked_reel_days(c)     # the booking the card announced is the one made
    assert days == set() and c._reel_slot("next", now, days) == datetime.fromisoformat(forecast["slot"])
    reasons = release_gate.check(str(db.db_path))            # a deploy still waits, and is told the fix
    assert any("unreadable time: fix it on Posting with Change time or Cancel booking" in r for r in reasons)


# ---------------------------------------------------------------- N3: the remaining readers of damaged records
def test_n3a_a_damaged_timings_file_never_breaks_the_progress_estimate(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src import telegram_bot
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    start = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    healthy = [{"stage": "script", "seconds": 60, "at": (start + timedelta(minutes=1)).isoformat()},
               {"stage": "review_proxy", "seconds": 60, "at": (start + timedelta(minutes=5)).isoformat()}]
    for name, data in (("run_a", healthy), ("run_b", [{"stage": "script", "seconds": 60, "at": 5}] + healthy),
                       ("run_c", "[" * 50000)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "timings.json").write_text(data if isinstance(data, str) else json.dumps(data),
                                                      encoding="utf-8")
    assert telegram_bot.typical_run_seconds() == 5 * 60   # the healthy run's length; the damaged ones are passed over


@pytest.mark.parametrize("history", [None, "earlier", {"file": "x.jpg"}, [None]])
def test_n3b_a_damaged_rejection_history_is_caught_before_vision_quota_and_selection(db, tmp_path, monkeypatch,
                                                                                     history):
    from src import asset_pipeline, image_review
    from src.credits import record_problem
    first, second = db.list_all_topics()[:2]
    damaged, healthy = tmp_path / first["id"], tmp_path / second["id"]
    _pool(damaged, extra={"rejected_by_review": history})
    _pool(healthy, reviewed=True)
    assert "rejection history" in record_problem(json.loads((damaged / "credits.json").read_text(encoding="utf-8")))
    asked = []
    monkeypatch.setattr(image_review, "_verdicts", lambda *a, **k: asked.append(a) or {})
    summary = image_review.review_pool(first, damaged, force=True)
    assert "unreadable" in summary["status"] and not asked              # no vision call was made
    assert "unreadable" in asset_pipeline.not_ready_reason(first["id"], tmp_path)
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, assets_dir=None:
                        bool(load_credits(assets_dir / topic["id"])["reviewed"]))
    skipped = []
    assert asset_pipeline.first_ready([first, second], tmp_path, skipped)["id"] == second["id"]
    assert skipped and "unreadable" in skipped[0][1]


def test_n2_a_tiktok_with_an_unreadable_time_after_its_reel_posted_names_what_works(db, tmp_path, monkeypatch):
    from datetime import UTC, datetime
    first = db.list_all_topics()[0]
    _booked_episode(db, "posted", first["id"], None)
    db.update_run("posted", "published")
    reel = next(p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == "reel")
    db.update_scheduled_post(reel["id"], "published")
    tiktok = next(p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == "tiktok")
    said = []
    c = _coordinator(db, said)
    monkeypatch.setattr(c, "_recover_photo_claims", lambda: None, raising=False)
    monkeypatch.setattr(c, "_post_carousel_if_due", lambda now: None, raising=False)
    c._post_due(datetime.now(UTC))
    assert len(said) == 1 and "Cancel TikTok" in said[0] and "fix its Reel" not in said[0]
    bot, wire, _, _ = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo,
                                          assets_dir=tmp_path / "assets", run_actions={"cancelpost": c.cancel_post})
    wire.messages[42] = {"text": "Posting"}
    episode = _tap_now(bot, handle, wire, f"cpost:{db.run_key('posted')}")
    assert f"cancelask:{tiktok['id']}" in episode            # the screen offers the action the hold names
    assert f"cancelpost:{tiktok['id']}" in _tap_now(bot, handle, wire, f"cancelask:{tiktok['id']}")
    _tap_now(bot, handle, wire, f"cancelpost:{tiktok['id']}")
    assert not db.list_scheduled_posts(("pending",), run_id="posted")
