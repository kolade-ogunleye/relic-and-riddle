"""The release candidate's dev rehearsal (2026-12-07, c3923b13): the Telegram defects it found, each driven through the
real dispatch (`_process_update`) with a fake Bot API that keeps ids, edits, deletions and every call. Nothing calls
Telegram (tests/telegram_guard.py stays on)."""
import html
import json
import time

import pytest
import test_daemon_wiring
import test_health_probes
from test_daemon_wiring import FakeScheduler
from test_ui01e_review_panel import (
    a_review,
    caption,
    deliver,
    make_bot,
    rows,
    tap,
)

import main
from src import config

daemon_env = test_daemon_wiring.daemon_env      # the daemon's stand-ins (a fixture of that module)
configured = test_health_probes.configured      # the live probe's stand-in services (a fixture of that module)
RUN_CYCLE = main.PipelineCoordinator.run_cycle   # the real one, before a daemon test's stand-in replaces the class


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def screens(text_for):
    """A command handler whose every screen is a (text, buttons) reply: what it was asked is kept."""
    asked = []

    def handler(command, args):
        asked.append((command, args))
        return text_for(command, args), [[{"text": "x", "callback_data": "cdash:"}]]
    handler.asked = asked
    return handler


def poll(bot, update, handler):
    """One update through the bot's real poll (poll_once: admission, the panel's revision and ← trail, dispatch);
    the fake Bot API answers getUpdates with it."""
    fake = bot._api
    waiting = [update]

    def api(method, timeout=30, **kw):
        if method == "getUpdates":
            return [waiting.pop()] if waiting else []
        return fake(method, timeout=timeout, **kw)
    bot._api = api
    bot.layout.start = lambda: None                                       # the renderer's thread is not started
    try:
        bot.poll_once(handler, timeout=0)
    finally:
        bot._api = fake


def press(bot, data, mid, handler, qid):
    """A tap on message `mid` as Telegram sends it: the message carries its photo or video when it has one."""
    shown = getattr(bot._api, "messages", {}).get(mid) or {}
    media = shown.get("media") or {}
    kind = (media.get("type") if isinstance(media, dict) else None) or {"sendPhoto": "photo", "sendVideo": "video"}.get(
        shown.get("kind"))
    message = {"message_id": mid, "chat": {"id": 100}, **({kind: [{"file_id": "f"}]} if kind else {})}
    poll(bot, {"update_id": 5000 + qid, "callback_query": {"id": f"cq{qid}", "from": {"id": 7}, "data": data,
                                                           "message": message}}, handler)


def typed(bot, text, message_id, handler):
    poll(bot, {"update_id": message_id, "message": {"message_id": message_id, "text": text, "chat": {"id": 100},
                                                    "from": {"id": 7}, "date": int(bot.review.clock())}}, handler)


class Inline:
    """An executor that runs a job where it is submitted (the bot's slow commands), so its screen is drawn at once."""

    def submit(self, work):
        work()


def back_labels(fake, mid):
    return [b["text"] for row in rows(fake, mid) for b in row if str(b.get("text", "")).startswith("←")]


# ------------------------------------------------------------------------------------------------ D-04
@pytest.mark.parametrize("typed_text, tapped, came_back_to", [
    ("/posts", "cslots:", "← Posting"),          # seen: /posts → Slots said "← History"
    ("/help", "chelp:Topics", None),             # seen: /help → Topics said "← Reviews"; a Help page replaces Help
    ("/music", "mlibrary:", "← Music"),          # seen: /music → Approved tracks said "← Jobs"
    ("/status", "canalytics:", "← Status"),      # seen: /status → Audience said "← Music library"
    ("/photos", "imagepick:", "← Pictures"),     # seen: /photos → Photo sets said "← Slots"
], ids=["posts", "help", "music", "status", "photos"])
def test_d04_a_typed_command_starts_the_back_trail_so_the_next_screen_goes_back_to_it(db, monkeypatch, typed_text,
                                                                                      tapped, came_back_to):
    from src.telegram_ui import SCREENS
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())          # /status, /music: their jobs run at once
    dash = bot.show_dashboard("🏛️ home", [[{"text": "x", "callback_data": "cdash:"}]])
    handler = screens(lambda command, args: f"<b>{command}</b> {args}")
    press(bot, "chistory:", dash, handler, 1)                         # a screen tapped before the typed command
    assert back_labels(fake, bot._current_panel(dash)) == ["← Reviews"]
    typed(bot, typed_text, 901, handler)
    panel = bot._current_panel(dash)
    assert bot._panel_trail[panel][0] == "cdash:" and "chistory:" not in bot._panel_trail[panel]
    press(bot, tapped, panel, handler, 2)
    panel = bot._current_panel(dash)
    if came_back_to is None:                                          # a page of the same screen: 🏠 only
        assert back_labels(fake, panel) == []
        return
    assert back_labels(fake, panel) == [came_back_to]
    back = next(b["callback_data"] for row in rows(fake, panel) for b in row if b["text"] == came_back_to)
    assert SCREENS[back.partition(":")[0]][1] == came_back_to.removeprefix("← ")
    press(bot, back, panel, handler, 3)                               # ← replays the typed screen's callback
    assert handler.asked[-1][0] == back.partition(":")[0]
    assert 901 in fake.deleted


def test_d04_typed_callback_maps_each_handler_name_to_the_callback_that_draws_its_screen():
    from src.telegram_ui import SCREENS, TYPED_SCREENS, typed_callback
    assert typed_callback("posts") == "cposts:" and typed_callback("cslots") == "cslots:"
    assert typed_callback("history") == "chistory:" and typed_callback("images") == "cimages:"
    assert typed_callback("analytics", "instagram") == "canalytics:instagram"
    assert typed_callback("analytics", "x" * 80) == "canalytics:"           # never over a button's 64 bytes
    assert typed_callback("review", "4") is None                              # starts a job: never replayed
    assert typed_callback("bump", "2") is None                                # not a screen
    assert all(SCREENS[typed] is SCREENS[key] for typed, key in TYPED_SCREENS.items())


# ------------------------------------------------------------------------------------------------ D-06
def test_d06_covers_profile_grid_tile_opens_on_the_first_tap_and_the_review_panel_is_never_posted_again(
        db, tmp_path, monkeypatch):
    """Seen: 🎨 Covers from the review, then Profile-grid tile: "⚠ Could not open Covers. Try again." and the review
    panel posted again. The real Covers screen (control.make_command_handler) draws its photo in the dashboard."""
    from PIL import Image

    from src.control import make_command_handler
    bot, fake = make_bot(db, monkeypatch)
    bot._heard_at = time.time()   # polling already: a started bot gives the review's Approve a new number (rc92)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    dash = bot.show_dashboard("🏛️ home", [[{"text": "x", "callback_data": "cdash:"}]])
    root, payload = a_review(db, tmp_path, monkeypatch, "run_cov_tile")
    Image.new("RGB", (30, 30), "green").save(root / "thumbnail_profile_grid.jpg")
    review = deliver(bot, db, root, payload, "run_cov_tile")
    key = db.run_key("run_cov_tile")
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    review_before = dict(fake.messages[review])
    press(bot, f"ccov:{key}", review, handler, 10)                        # 🎨 Covers on the review panel
    panel = bot._current_panel(dash)
    assert "Final cover" in (fake.messages[panel].get("caption") or json.loads(
        fake.messages[panel].get("media", "{}") if isinstance(fake.messages[panel].get("media"), str)
        else json.dumps(fake.messages[panel].get("media") or {})).get("caption", ""))
    grid = next(b["callback_data"] for row in rows(fake, panel) for b in row if "Profile-grid tile" in b["text"])
    fake.calls.clear()
    press(bot, grid, panel, handler, 11)                                  # Profile-grid tile, first tap
    shown = bot._current_panel(dash)
    sent = [m for m, _ in fake.calls if m.startswith("send")]
    edits = [(m, d) for m, d in fake.calls if m == "editMessageMedia"]
    assert edits and all(int(d["message_id"]) == shown for _, d in edits)
    assert "Profile-grid tile" in (fake.messages[shown].get("caption") or "")
    assert "Could not open" not in json.dumps(fake.messages[shown], ensure_ascii=False)
    assert sent == []                                                     # nothing posted: no review panel again
    assert fake.messages[review] == review_before and review not in fake.deleted


def test_d06_a_picture_panel_that_is_gone_gets_its_picture_sent_fresh_and_the_layout_order_holds(
        db, tmp_path, monkeypatch):
    """"message to edit not found" on the dashboard's picture (cleared from the chat meanwhile): the tile is sent fresh
    as the panel, never "Could not open Covers". With a progress and a review panel below the dashboard, the fresh
    picture is never left under them (S-2): they are posted again below it, in the layout's order (notifications,
    dashboard, progress, review), and their old copies go."""
    from PIL import Image

    from src.control import make_command_handler
    from src.telegram_layout import slot_message
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    bot.layout.repost.sleep = lambda s: None
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    dash = bot.show_dashboard("🏛️ home", [[{"text": "x", "callback_data": "cdash:"}]])
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_prog", topic)
    db.update_run("run_prog", "producing", script_payload={"title": "Petra", "topic_id": topic})
    bot.send_progress_card("run_prog", "Petra")
    root, payload = a_review(db, tmp_path, monkeypatch, "run_cov_gone")
    Image.new("RGB", (30, 30), "green").save(root / "thumbnail_profile_grid.jpg")
    review = deliver(bot, db, root, payload, "run_cov_gone")
    key = db.run_key("run_cov_gone")
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, f"ccov:{key}", review, handler, 20)
    picture = bot._current_panel(dash)

    def layout():
        return [slot_message(db, "notifications"), int(db.get_setting("telegram_dashboard_id")),
                slot_message(db, "progress:run_prog"), slot_message(db, "review")]
    before = layout()
    assert before == sorted(before) and before[1] == picture
    grid = next(b["callback_data"] for row in rows(fake, picture) for b in row if "Profile-grid tile" in b["text"])
    fake.deleted.add(picture)                                             # gone from the chat
    fake.calls.clear()
    press(bot, grid, picture, handler, 21)
    sent = [m for m, _ in fake.calls if m.startswith("send")]
    assert sent[0] == "sendPhoto" and sent.count("sendPhoto") == 1        # the tile, fresh, once
    fresh = bot._current_panel(picture)
    assert fresh != picture and db.get_setting("telegram_dashboard_id") == str(fresh)
    assert "Profile-grid tile" in fake.messages[fresh]["caption"] and bot._is_media(fresh)
    assert not any("Could not open" in json.dumps(d, ensure_ascii=False) for _, d in fake.calls)
    after = layout()
    assert after[0] == before[0]                                          # the pinned panel stays
    assert after == sorted(after), after                                  # notifications, dashboard, progress, review
    assert after[1] == fresh and after[2] != before[2] and after[3] != before[3]
    gone = set(fake.deleted) | {int(m) for meth, d in fake.calls if meth == "deleteMessages"
                                for m in json.loads(d["message_ids"])}
    assert {before[2], before[3]} <= gone                                 # the old copies above it went


# ------------------------------------------------------------------------------------------------ D-01
def test_d01_right_after_a_resend_the_needs_you_item_says_the_true_window_end_and_the_title_once(
        db, tmp_path, monkeypatch):
    """Seen: right after a resend the item said "<title> closes first, at 05:35" (the resend time a day later: the
    24 h placeholder record_approval wrote) while the card said 17:35, until the review's wait narrowed it. The
    delivery now writes the window the card states; the item reads that, in POST_TIMEZONE, and names the run once."""
    import time

    from src import notice_conditions, notifications
    from src.local_time import show
    from src.telegram_layout import slot_message
    real_scan = notice_conditions.current
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(notice_conditions, "current", real_scan)           # the REAL condition scan
    window = 12 * 3600
    bot.approval_window = lambda: window                                    # as the coordinator sets it (QF-43)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_resent")
    deliver(bot, db, root, payload, "run_resent")
    assert db.mark_review_stale("run_resent")                               # its window passed: timed out
    key = db.run_key("run_resent")

    def handler(command, args):                                             # main.resend_for_review's delivery
        assert command == "resend"
        bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, db.resolve_run(args))
        return "Sending it for review again…"
    pin = slot_message(db, "notifications")
    before = time.time()
    press(bot, f"resend:{key}", pin, handler, 30)
    closes = float(db.get_approval("run_resent")["expires_at"])
    assert before + window - 5 <= closes <= time.time() + window             # the true end, from the delivery
    bot.layout.tick(force=True)                                             # the renderer's next round
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "cond:reviews"]
    label = db.run_name("run_resent")   # rc-notehead: its short name, and the run is the item's
    assert item["subject"] == label and item["run_id"] == "run_resent"
    assert item["body"] == f"Decide by {html.escape(notice_conditions.closes_text(closes))}."
    assert show(before + 86400, "%H:%M") not in item["body"]                 # never the placeholder's time
    notifications.set_view(db, 1, item["id"], 1)                            # its item page, as ① opens it
    page, _ = notifications.render(db)
    assert notifications.plain(page).count(label) == 1                     # the title once (it was twice)


@pytest.mark.parametrize("operator_zone, audience_zone", [("Europe/London", "America/New_York"),
                                                            ("America/Denver", "America/New_York")])
def test_m1_the_close_time_is_stated_as_the_card_states_it_when_the_two_zones_differ(
        db, tmp_path, monkeypatch, operator_zone, audience_zone):
    """M-1: the item printed an unlabelled HH:MM in DEFAULT_TIMEZONE (local_time.show) while the card states the close
    time with post_schedule.fmt: the operator's time and zone, the audience's POST_TIMEZONE time in brackets. A review
    delivered through the real send_approval_request, the REAL condition scan on the renderer's round."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from src import notice_conditions, notifications, post_schedule
    monkeypatch.setattr(config, "TIMEZONE", operator_zone)
    monkeypatch.setattr(config, "POST_TIMEZONE", audience_zone)
    real_scan = notice_conditions.current
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(notice_conditions, "current", real_scan)
    bot.approval_window = lambda: 6 * 3600
    root, payload = a_review(db, tmp_path, monkeypatch, "run_zones")
    deliver(bot, db, root, payload, "run_zones")
    closes = float(db.get_approval("run_zones")["expires_at"])
    bot.layout.tick(force=True)
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "cond:reviews"]
    at = datetime.fromtimestamp(closes, UTC)
    stated = post_schedule.fmt(at)                                          # the card's own formatter
    assert item["body"] == f"Decide by {html.escape(stated)}."
    audience = at.astimezone(ZoneInfo(audience_zone))
    mine = at.astimezone(ZoneInfo(operator_zone))
    assert audience.strftime("%H:%M %Z") in item["body"] and "audience" in item["body"]   # the ruled zone, labelled
    assert mine.strftime("%H:%M %Z") in item["body"]


def test_s3_a_resend_being_made_again_never_says_a_close_time_already_past(db, tmp_path, monkeypatch):
    """S-3: a resend reopens the timed-out review keeping its old, past expires_at while the review video is made
    again (minutes); the item said "Closes at <that past time>". The real resend (main's _request_approval): while
    the video is made the item names no close time, and once delivered it states the new window's end."""
    import time
    from types import SimpleNamespace

    from src import notice_conditions, notifications, telegram_state
    real_scan = notice_conditions.current
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(notice_conditions, "current", real_scan)
    bot.approval_window = lambda: 6 * 3600
    root, payload = a_review(db, tmp_path, monkeypatch, "run_remade")
    deliver(bot, db, root, payload, "run_remade")
    past = time.time() - 3600
    with db._conn() as conn:                                                # its window ended an hour ago: timed out
        conn.execute("UPDATE approvals SET expires_at=?, decision='timeout' WHERE run_id=?", (past, "run_remade"))
    db.update_run("run_remade", "timeout")
    seen = []

    def remade(run, on_encode=None):                                       # the proxy is made again (ffmpeg)
        on_encode()
        bot.layout.tick(force=True)                                         # the renderer's round meanwhile
        seen.extend(i["body"] for i in notifications.open_items(db) if i["dedupe_key"] == "cond:reviews")
        return root / "master.mp4"
    monkeypatch.setattr(telegram_state, "review_video", remade)
    # the wait after the delivery is not this test's: another wait owns it
    coordinator = SimpleNamespace(db=db, telegram_bot=bot, _decide_review=lambda run_id, act, **k: (None, None))
    monkeypatch.setattr(main.PipelineCoordinator, "_recredited", lambda self, run: run)
    main.PipelineCoordinator._request_approval(coordinator, "run_remade", True, True)
    assert db.get_approval("run_remade")["decision"] == "pending"           # reopened
    assert seen == ["It waits for you."]                                     # no close time while it was made
    closes = float(db.get_approval("run_remade")["expires_at"])
    assert closes > time.time()                                             # the delivery recorded the new window
    bot.layout.tick(force=True)
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "cond:reviews"]
    assert item["body"] == f"Decide by {html.escape(notice_conditions.closes_text(closes))}."


# ------------------------------------------------------------------------------------------------ D-03
def test_d03_status_and_the_dashboard_count_a_timed_out_review_the_same_way(db, tmp_path, monkeypatch):
    """Seen: Status "Waiting for your review: 0" while the dashboard said "Reviews (1)" for a timed-out review. Both
    count with control.reviews_waiting now: the tapped Status says 1 and names it, as the dashboard's button does."""
    from test_ui01b_dashboard_in_place import a_pending_review

    from src import control
    from src.control import make_command_handler
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    a_pending_review(db, tmp_path, "run_waits", expires=1_900_000_000.0)
    a_pending_review(db, tmp_path, "run_lapsed", expires=1_900_000_000.0)
    assert db.mark_review_stale("run_lapsed")                              # its window passed: timed out
    dash = bot.show_dashboard()                                             # the real dashboard
    reviews = [b["text"] for row in rows(fake, dash) for b in row if b["callback_data"] == "creviews:"]
    assert reviews == ["🎬 Reviews (2)"]
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, "cstat:", dash, handler, 40)
    status = fake.messages[bot._current_panel(dash)]["text"]
    assert "• Waiting for your review: 2" in status
    named = {run: html.escape(db.run_label(run)) for run in ("run_waits", "run_lapsed")}
    assert f"◦ {named['run_waits']}\n" in status and f"◦ {named['run_lapsed']} · timed out" in status
    pending, timed_out = control.reviews_waiting(db)                        # the one helper both count with
    assert [p["run_id"] for p in pending] == ["run_waits"] and [r["run_id"] for r in timed_out] == ["run_lapsed"]


# ------------------------------------------------------------------------------------------------ D-05
def test_d05_preparing_the_review_video_closes_once_the_card_is_delivered(db, tmp_path, monkeypatch):
    """Seen: "Preparing the review video of … the review card follows" stayed in Info after the card arrived. A
    resend whose review video is made again says it while it is made, and the delivery closes it."""
    from src import notifications, telegram_state
    from src.telegram_bot import send_prepared_review
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_reencode")
    deliver(bot, db, root, payload, "run_reencode")
    assert db.mark_review_stale("run_reencode")
    key = db.run_key("run_reencode")
    preparing = []

    def remade(run, on_encode=None):                                       # the proxy is made again (ffmpeg)
        on_encode()
        preparing.extend(i["title"] for i in notifications.recent(db) if "Preparing the review video" in
                         notifications.plain(i["title"] + " " + i["body"]))
        return root / "master.mp4"
    monkeypatch.setattr(telegram_state, "review_video", remade)

    def handler(command, args):                                             # the resend's delivery
        run_id = db.resolve_run(args)
        send_prepared_review(bot, db, db.get_run(run_id), root / "thumbnail_cover.jpg", payload)
        return "Sending it for review again…"
    press(bot, f"resend:{key}", bot.review.message(), handler, 50)
    assert preparing                                                        # noted while it was made (rc92)
    assert db.get_approval("run_reencode")["decision"] == "pending" and not db.review_stale("run_reencode")
    still = [i for i in notifications.open_items(db)
             if "Preparing the review video" in notifications.plain(i["title"] + " " + i["body"])]
    assert still == []                                                      # the card is here: the item is done


# ------------------------------------------------------------------------------------------------ D-07
def test_d07_progress_opened_from_a_queue_page_has_one_way_to_the_queue(db, monkeypatch):
    """Seen: Progress showed "📋 Queue" and "← Queue" when ← already went to the Queue (its page). One way back."""
    from src.control import make_command_handler
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    dash = bot.show_dashboard()
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, "qrefresh:", dash, handler, 60)
    press(bot, "qpage:0", bot._current_panel(dash), handler, 61)          # a page of the Queue (◀, ⏮, ▶ …)
    press(bot, "cprog:", bot._current_panel(dash), handler, 62)
    panel = bot._current_panel(dash)
    assert "Nothing is being made right now" in fake.messages[panel]["text"]
    shown = [b["text"] for row in rows(fake, panel) for b in row]
    queue = [t for t in shown if "Queue" in t]
    assert queue == ["← Queue"]                                           # never "📋 Queue" beside it
    assert "📊 Full status" in shown and shown.count("🏠 Dashboard") == 1
    press(bot, "cdash:", panel, handler, 63)                              # from the Dashboard, 📋 Queue stays
    press(bot, "cprog:", bot._current_panel(dash), handler, 64)
    shown = [b["text"] for row in rows(fake, bot._current_panel(dash)) for b in row]
    assert "📋 Queue" in shown and not any(t.startswith("←") for t in shown)


def test_d07_with_nav_keeps_pager_arrows_item_buttons_and_actions_of_the_same_screen():
    from src.telegram_ui import with_nav
    rows_ = [[{"text": "◀", "callback_data": "qpage:0"}, {"text": "📋 Queue", "callback_data": "qrefresh:"}],
             [{"text": "Review 2", "callback_data": "chist:k2"}]]
    texts = [b["text"] for row in with_nav(rows_, "qpage:1") for b in row]
    assert texts == ["◀", "Review 2", "← Queue", "🏠 Dashboard"]
    texts = [b["text"] for row in with_nav(rows_, "chist:k1") for b in row]
    assert "Review 2" in texts and "📋 Queue" in texts                    # another item of the same screen stays


# ------------------------------------------------------------------------------------------------ D-08
def test_d08_the_carousel_previews_billed_call_is_the_previews_cost_never_writer(db, tmp_path, monkeypatch):
    """Seen: the preview's paid fallback (its scene plan, an llm.task("scene_plan") call) booked to the run as
    "writer", so the card said "This run: $0.01 (writer $0.01)". 🖼 Preview carousel, tapped on the review panel,
    runs the coordinator's real preview_carousel; every call it makes is the "carousel preview" stage now."""
    from types import SimpleNamespace

    from PIL import Image

    import main
    from src import carousel_lazy, llm
    from src.control import make_command_handler
    from src.run_cost import format_run_cost_line
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_car_cost", slides=0)
    (root / carousel_lazy.PLAN).write_text("{}", encoding="utf-8")   # planned: drawn at its slot (QF-81)
    mid = deliver(bot, db, root, payload, "run_car_cost")
    key = db.run_key("run_car_cost")
    tap(bot, f"rvt:{key}:pst", mid)
    stage = root / carousel_lazy.STAGE
    (stage / "carousel").mkdir(parents=True)
    Image.new("RGB", (20, 20), "green").save(stage / carousel_lazy.SHEET)
    Image.new("RGB", (20, 20), "green").save(stage / "carousel" / "carousel_slide_01.jpg")

    def draw(run_dir, payload_, generator, auditor, in_use=None):     # the drawing's own billed call
        with llm.task("scene_plan"):                                    # as scene_planner.plan_scenes labels it
            db.record_llm_usage("model (paid fallback)", 10, 10, 0, 0.014, task="paid-fallback:heavy")
        return {"slides": {"carousel": [{"name": "carousel_slide_01.jpg"}]}, "alts": {"carousel": ["A slide."]}}
    monkeypatch.setattr(carousel_lazy, "draw", draw)
    coordinator = SimpleNamespace(db=db, multiformat_gen=None, _photo_in_use=lambda run_id: set())
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo, run_actions={
        "carpreview": lambda run_id: main.PipelineCoordinator.preview_carousel(coordinator, run_id)})
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    press(bot, f"rvx:{key}", mid, handler, 70)                             # 🖼 Preview carousel
    with db._conn() as conn:
        booked = [tuple(r) for r in conn.execute("SELECT task, run_id, stage FROM llm_usage")]
    assert booked == [("paid-fallback:heavy", "run_car_cost", "preview")]
    line = format_run_cost_line(db, "run_car_cost")
    assert line == "💳 <b>This run:</b> $0.01 (carousel preview $0.01)" and "writer" not in line
    assert "Carousel preview 1 of" in caption(fake, mid)                  # the preview was shown in the panel


# ------------------------------------------------------------------------------------------------ U-05
@pytest.mark.parametrize("tab", ["pst", "scr", "chk", "pic"])
def test_u05_the_open_tab_is_named_in_the_head_and_the_way_back_is_explicit(db, tmp_path, monkeypatch, tab):
    """Operator: "• Posts" was unclear. Opening a tab (a real tap through poll_once) names it in the head line; the
    keyboard has no button for the open tab (batch 2026-12-09: "✓ Pictures" re-opened the same tab and read as
    broken) and offers "← Summary" on a row of its own."""
    from src.review_panel import TABS
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_tabs")
    mid = deliver(bot, db, root, payload, "run_tabs")
    key = db.run_key("run_tabs")
    press(bot, f"rvt:{key}:{tab}", mid, lambda c, a: "", 80)
    head = (fake.messages[mid].get("caption") or "").split("\n", 1)[0]
    assert f"· {TABS[tab]}" in head
    assert not [b for row in rows(fake, mid) for b in row if b.get("callback_data") == f"rvt:{key}:{tab}"]
    assert [{"text": "← Summary", "callback_data": f"rvt:{key}:sum"}] in rows(fake, mid)
    assert not any(b["text"].startswith(("•", "✓")) for row in rows(fake, mid) for b in row)


# ------------------------------------------------------------------------------------------------ D-10
SUMMARY_HEAD = "<b>🎬 Review 1 of 1</b>" + chr(10)   # Summary's head names no tab


def full_caption_sent(fake):
    return [mid for mid, m in fake.messages.items() if "Current caption" in str(m.get("text") or "")]


def test_d10_cancel_on_edit_text_returns_to_summary_and_takes_the_current_caption_away(db, tmp_path, monkeypatch):
    """Seen: Cancel on Edit text (tapped on Summary) left the panel on "Posts 1/9", and the "📄 Current caption"
    message stayed in the chat."""
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_edit_cancel")
    mid = deliver(bot, db, root, payload, "run_edit_cancel")
    assert caption(fake, mid).startswith(SUMMARY_HEAD)      # Summary: its head names no tab
    edit = next(b["callback_data"] for row in rows(fake, mid) for b in row if "Edit text" in b["text"])
    press(bot, edit, mid, lambda c, a: "", 90)                             # ✏️ Edit text, on Summary
    assert "✏️ <b>Edit the post text</b>" in caption(fake, mid)
    full = next(b["callback_data"] for row in rows(fake, mid) for b in row if b["text"] == "📄 Full caption")
    press(bot, full, mid, lambda c, a: "", 91)
    [sent] = full_caption_sent(fake)
    cancel = next(b["callback_data"] for row in rows(fake, mid) for b in row if b["text"] == "Cancel")
    press(bot, cancel, mid, lambda c, a: "", 92)
    assert caption(fake, mid).startswith(SUMMARY_HEAD)      # back on Summary, where it was tapped
    assert "Edit the post text" not in caption(fake, mid)
    assert sent in fake.deleted                                              # the helper message went with it
    assert db.get_approval("run_edit_cancel")["decision"] == "pending" and not bot.review.armed()


def test_d10_the_current_caption_message_leaves_when_the_new_text_is_taken(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_edit_save")
    mid = deliver(bot, db, root, payload, "run_edit_save")
    edit = next(b["callback_data"] for row in rows(fake, mid) for b in row if "Edit text" in b["text"])
    press(bot, edit, mid, lambda c, a: "", 93)
    full = next(b["callback_data"] for row in rows(fake, mid) for b in row if b["text"] == "📄 Full caption")
    press(bot, full, mid, lambda c, a: "", 94)
    [sent] = full_caption_sent(fake)
    seen = []

    def handler(command, args):
        seen.append(command)
        return "❌ Not changed: the new caption failed the fact check."
    typed(bot, "A new caption for the Reel.", 995, handler)
    from tests.test_ui01e_review_panel import settled
    settled(bot)   # the edit runs as a job (rc90)
    # rc92: the text was refused, so it stays in the chat; the helper message goes
    assert seen == ["edittext"] and sent in fake.deleted and 995 not in fake.deleted


# ------------------------------------------------------------------------------------------------ P-02
def _worker_popen(monkeypatch, refused: bool, items: list, crash_code: int = 1):
    """subprocess.Popen for run_in_worker that runs the worker's own command line (main.main(["run", …])) in this
    process: the REAL run_cycle up to its pre-flight, with a pre-flight whose live services check failed, and the REAL
    run command writing its result file and returning its exit code. A crash (`refused` False) is a worker that died
    with exit 1 and wrote nothing."""
    from types import SimpleNamespace

    import main

    class Worker:
        run_cycle = RUN_CYCLE

        def __init__(self, **kw):
            self.telegram_bot = SimpleNamespace()
            self.db = SimpleNamespace()
            self.health_checker = SimpleNamespace(voice_fallback=None, run_all=lambda **kw: {
                "all_passed": False, "details": {"services": {
                    "passed": False, "required": True, "msg": "Azure Speech rejected the key/region (HTTP 401)"}}})
            self._alert = lambda text, **item: items.append((text, item))

    def popen(cmd, **kw):
        if not refused:
            return SimpleNamespace(returncode=crash_code, communicate=lambda **k: (None, "Traceback: boom"))
        daemon_coordinator = main.PipelineCoordinator
        monkeypatch.setattr(main, "PipelineCoordinator", Worker)
        try:
            code = main.main(cmd[3:])
        except SystemExit as e:   # c3923b13: the pre-flight's SystemExit ends the worker with exit 1, no result
            code = 1 if e.code not in (0, None) else 0
        finally:
            monkeypatch.setattr(main, "PipelineCoordinator", daemon_coordinator)
        return SimpleNamespace(returncode=code, communicate=lambda **k: (None, ""))
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes"):
        monkeypatch.setattr(main, name, lambda *a, **k: [])
    return popen


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_p02_a_preflight_refusal_is_said_once_never_as_a_crash(daemon_env, monkeypatch, dry_run):
    """Seen on production at 07:00: "Run not started: a pre-flight check failed · services: Azure Speech rejected
    the key/region (HTTP 401)", then "💥 The run's worker process crashed (exit 1 / 0x00000001)". The daily job's
    worker (run_in_worker) is refused by its pre-flight: one Needs-you item, keyed preflight, and no crash item."""
    import main
    items, notes = [], []
    popen = _worker_popen(monkeypatch, refused=True, items=items)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: notes.append("ping"))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda db, te=None: [])
    main.PipelineCoordinator().telegram_bot.service_stopped = lambda: None   # the clean chat's shutdown step
    main.main(["daemon", "--time", "07:00"] + (["--dry-run"] if dry_run else []))
    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.notify = lambda text, *a, **k: notes.append(text)
    monkeypatch.setattr(main.notifications, "say", lambda send, text, **k: send(text, **k))
    daily = next(f for f, t, _ in FakeScheduler.instances[-1].jobs
                 if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    monkeypatch.setattr(main.subprocess, "Popen", popen)                     # only the worker's launch
    daily(content_format="reel")
    assert [item.get("key") for _, item in items] == ["preflight"]                  # said once, by the pre-flight
    assert "No run could start" in items[0][0]
    assert not any("crashed" in str(n) or "ended without finishing" in str(n) for n in notes)


@pytest.mark.parametrize("code", [1, 3], ids=["exit-1", "exit-3"])
def test_p02_control_a_worker_that_really_crashes_is_still_reported_as_a_crash(daemon_env, monkeypatch, code):
    """A worker that died without writing its result is a crash, whatever its exit code. Exit 3 too (S-1): a native
    abort() on Windows can exit 3; only the result file ("preflight_failed") makes a pre-flight refusal."""
    import main
    items, notes = [], []
    popen = _worker_popen(monkeypatch, refused=False, items=items, crash_code=code)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: notes.append("ping"))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda db, te=None: [])
    main.PipelineCoordinator().telegram_bot.service_stopped = lambda: None   # the clean chat's shutdown step
    main.main(["daemon", "--time", "07:00"])
    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.notify = lambda text, *a, **k: notes.append(text)
    monkeypatch.setattr(main.notifications, "say", lambda send, text, **k: send(text))
    daily = next(f for f, t, _ in FakeScheduler.instances[-1].jobs
                 if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    monkeypatch.setattr(main.subprocess, "Popen", popen)                     # only the worker's launch
    daily(content_format="reel")
    assert items == [] and any("A run crashed" in str(n) and f"exit {code}" in str(n) for n in notes)


# ------------------------------------------------------------------------------------------------ P-01
@pytest.fixture
def azure_rejected(configured, monkeypatch):
    """The live probe's services (tests/test_health_probes.configured) with Azure Speech answering 401, as dev's and
    production's keys did, and ElevenLabs configured."""
    from src.audio_engine import AudioEngine
    state, _ = configured
    state["azure"] = 401
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "k" * 20)
    plan = {"tier": "starter", "used": 0, "limit": 30_000, "status": "active"}
    monkeypatch.setattr(AudioEngine, "voice_quota", lambda self: dict(plan))
    return state, plan


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_p01_a_rejected_fallback_key_is_a_note_when_elevenlabs_voices_the_run(azure_rejected, dry_run):
    from src.ops import PreFlightHealthChecker
    checker = PreFlightHealthChecker()
    ok, msg = checker.probe_live_services(dry_run=dry_run)
    assert ok, msg                                                             # the run starts
    assert "Azure Speech rejected the key/region (HTTP 401): fallback voice only, the run uses ElevenLabs" in msg
    assert checker.voice_fallback == "Azure Speech rejected the key/region (HTTP 401)"


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_p01_a_rejected_azure_key_still_blocks_when_elevenlabs_cannot_voice_the_run(azure_rejected, dry_run):
    from src.ops import PreFlightHealthChecker
    _, plan = azure_rejected
    plan["tier"] = "free"                                                     # no plan that voices either run
    checker = PreFlightHealthChecker()
    ok, msg = checker.probe_live_services(dry_run=dry_run)
    assert not ok
    assert msg.startswith(("No working voice; " if dry_run else "No working commercially licensed voice; ")
                          + "Azure Speech rejected the key/region (HTTP 401)")
    assert not getattr(checker, "voice_fallback", None)


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_p01_an_unreachable_azure_is_treated_the_same(azure_rejected, monkeypatch, dry_run):
    import requests

    from src.ops import PreFlightHealthChecker

    def down(url, **kw):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr("src.ops.requests.post", down)
    checker = PreFlightHealthChecker()
    ok, msg = checker.probe_live_services(dry_run=dry_run)
    assert ok and "Azure Speech unreachable (ConnectionError): fallback voice only" in msg
    _, plan = azure_rejected
    plan["tier"] = "free"
    ok, msg = checker.probe_live_services(dry_run=dry_run)
    assert not ok and "Azure Speech unreachable (ConnectionError)" in msg


class _Started(Exception):
    """The run went on past its pre-flight (to purging the last run's files): the test stops it there."""


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_p01_the_run_starts_and_says_the_fallback_voice_once_as_an_info_item(azure_rejected, db, dry_run):
    """The real run_cycle with the real live probe: Azure 401 and a usable ElevenLabs plan start the run, with one
    info item (voice-fallback) that names what to do, and no pre-flight item. Azure answering again closes it."""
    from types import SimpleNamespace

    from src import notifications
    from src.ops import PreFlightHealthChecker
    items = []

    class Checker(PreFlightHealthChecker):
        def run_all(self, require_live=False, dry_run=False):
            ok, msg = self.probe_live_services(dry_run=dry_run)
            return {"all_passed": ok, "details": {"services": {"passed": ok, "required": True, "msg": msg}}}

    def stop():
        raise _Started()
    worker = SimpleNamespace(db=db, health_checker=Checker(), lifecycle_manager=SimpleNamespace(
        purge_intermediate_assets=stop), _alert=lambda text, **item: items.append((text, item)) or
        notifications.say(lambda t, **k: notifications.post(db, k.get("section") or notifications.INFO,
                                                             k.get("key") or "", "Fallback voice unavailable", t),
                          text, **item))
    with pytest.raises(_Started):
        RUN_CYCLE(worker, dry_run=dry_run, require_live=True)
    assert [item["key"] for _, item in items] == ["voice-fallback"]
    text, item = items[0]
    assert item["section"] == "info" and "Azure Speech rejected the key/region (HTTP 401)" in text
    assert "runs continue on ElevenLabs" in text and "AZURE_SPEECH_KEY" in text
    state, _ = azure_rejected
    state["azure"] = 200                                                      # fixed: nothing more is said
    assert notifications.has_key(db, "voice-fallback") and not notifications.has_open(db, "voice-fallback")   # rc92
    with pytest.raises(_Started):
        RUN_CYCLE(worker, dry_run=dry_run, require_live=True)
    assert not notifications.has_open(db, "voice-fallback") and len(items) == 1


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_s4_a_pre_flight_without_a_live_probe_never_says_an_earlier_probes_fallback_voice(azure_rejected, db,
                                                                                         monkeypatch, dry_run):
    """S-4: one long-lived checker runs the REAL run_all twice through the real run_cycle: a live probe (Azure 401,
    ElevenLabs voices the run) says the fallback voice once; the next pre-flight, with no live probe, knows nothing
    of the fallback voice and says nothing (it re-said the earlier probe's fault)."""
    from types import SimpleNamespace

    from src import notifications
    from src.ops import PreFlightHealthChecker
    monkeypatch.setattr(config, "BACKUP_ENABLED", False, raising=False)
    items = []
    checker = PreFlightHealthChecker()

    def passing(*a, **k):   # the local checks (binaries, disk, fonts, network)
        return True, "ok"
    for name in ("check_ffmpeg", "check_ffprobe", "check_disk_space", "check_fonts", "check_network",
                 "check_live_credentials"):
        monkeypatch.setattr(checker, name, passing)

    def stop():
        raise _Started()
    worker = SimpleNamespace(db=db, health_checker=checker, lifecycle_manager=SimpleNamespace(
        purge_intermediate_assets=stop), _alert=lambda text, **item: items.append((text, item)) or
        notifications.say(lambda t, **k: notifications.post(db, k.get("section") or notifications.INFO,
                                                             k.get("key") or "", "Fallback voice unavailable", t),
                          text, **item))
    with pytest.raises(_Started):
        RUN_CYCLE(worker, dry_run=dry_run, require_live=True)
    assert [item["key"] for _, item in items] == ["voice-fallback"]
    with pytest.raises(_Started):
        RUN_CYCLE(worker, dry_run=dry_run, require_live=False)               # no live probe this time
    assert checker.voice_fallback is None
    assert len(items) == 1                                                    # never said again from the old probe
