"""The release candidate's dev rehearsal (2026-12-07, c3923b13): the Telegram defects it found, each driven through the
real dispatch (`_process_update`) with a fake Bot API that keeps ids, edits, deletions and every call. Nothing calls
Telegram (tests/telegram_guard.py stays on)."""
import html
import json

import pytest
from test_ui01e_review_panel import (
    a_review,
    answers,
    caption,
    deliver,
    labels,
    make_bot,
    rows,
    tap,
)

from src import config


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


def test_d06_a_picture_panel_that_is_gone_gets_its_picture_sent_fresh_with_no_error_and_nothing_else_posted(
        db, tmp_path, monkeypatch):
    """"message to edit not found" on the dashboard's picture (cleared from the chat meanwhile): the tile is sent fresh
    as the panel, never "Could not open Covers", and no other message is posted."""
    from PIL import Image

    from src.control import make_command_handler
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    dash = bot.show_dashboard("🏛️ home", [[{"text": "x", "callback_data": "cdash:"}]])
    root, payload = a_review(db, tmp_path, monkeypatch, "run_cov_gone")
    Image.new("RGB", (30, 30), "green").save(root / "thumbnail_profile_grid.jpg")
    review = deliver(bot, db, root, payload, "run_cov_gone")
    key = db.run_key("run_cov_gone")
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, f"ccov:{key}", review, handler, 20)
    picture = bot._current_panel(dash)
    grid = next(b["callback_data"] for row in rows(fake, picture) for b in row if "Profile-grid tile" in b["text"])
    fake.deleted.add(picture)                                             # gone from the chat
    fake.calls.clear()
    press(bot, grid, picture, handler, 21)
    sent = [(m, d) for m, d in fake.calls if m.startswith("send")]
    assert [m for m, _ in sent] == ["sendPhoto"]                          # the tile, fresh; nothing else posted
    fresh = bot._current_panel(picture)
    assert fresh != picture and db.get_setting("telegram_dashboard_id") == str(fresh)
    assert "Profile-grid tile" in fake.messages[fresh]["caption"]
    assert not any("Could not open" in json.dumps(d, ensure_ascii=False) for _, d in fake.calls)
    assert bot._is_media(fresh)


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
    label = db.run_label("run_resent")
    assert item["subject"] == label
    assert item["body"] == f"Closes at {show(closes, '%H:%M')}."
    assert show(before + 86400, "%H:%M") not in item["body"]                 # never the placeholder's time
    notifications.set_view(db, 1, item["id"], 1)                            # its item page, as ① opens it
    page, _ = notifications.render(db)
    assert notifications.plain(page).count(label) == 1                     # the title once (it was twice)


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
    pending, timed_out = control.reviews_waiting(db)
    assert [p["run_id"] for p in pending] == ["run_waits"] and [r["run_id"] for r in timed_out] == ["run_lapsed"]
    dash = bot.show_dashboard()                                             # the real dashboard
    reviews = [b["text"] for row in rows(fake, dash) for b in row if b["callback_data"] == "creviews:"]
    assert reviews == ["🎬 Reviews (2)"]
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, "cstat:", dash, handler, 40)
    status = fake.messages[bot._current_panel(dash)]["text"]
    assert "• Waiting for your review: 2" in status
    named = {run: html.escape(db.run_label(run)) for run in ("run_waits", "run_lapsed")}
    assert f"◦ {named['run_waits']}\n" in status and f"◦ {named['run_lapsed']} · timed out" in status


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
        preparing.extend(i["title"] for i in notifications.open_items(db) if "Preparing the review video" in
                         notifications.plain(i["title"] + " " + i["body"]))
        return root / "master.mp4"
    monkeypatch.setattr(telegram_state, "review_video", remade)

    def handler(command, args):                                             # the resend's delivery
        run_id = db.resolve_run(args)
        send_prepared_review(bot, db, db.get_run(run_id), root / "thumbnail_cover.jpg", payload)
        return "Sending it for review again…"
    press(bot, f"resend:{key}", bot.review.message(), handler, 50)
    assert preparing                                                        # said while it was made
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
    root, payload = a_review(db, tmp_path, monkeypatch, "run_car_cost")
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
def test_u05_the_open_tab_is_marked_with_a_tick(db, tmp_path, monkeypatch, tab):
    """Operator: "• Posts" was unclear. Opening a tab (a real tap through poll_once) marks it "✓ Posts"; its callback
    is unchanged and the label fits 28 characters."""
    from src.review_panel import TABS
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "run_tabs")
    mid = deliver(bot, db, root, payload, "run_tabs")
    key = db.run_key("run_tabs")
    press(bot, f"rvt:{key}:{tab}", mid, lambda c, a: "", 80)
    marked = [b for row in rows(fake, mid) for b in row if b["callback_data"] == f"rvt:{key}:{tab}"]
    assert [b["text"] for b in marked] == [f"✓ {TABS[tab]}"] and len(marked[0]["text"]) <= 28
    assert not any(b["text"].startswith("•") for row in rows(fake, mid) for b in row)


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
    key = db.run_key("run_edit_cancel")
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
    assert seen == ["edittext"] and sent in fake.deleted and 995 in fake.deleted
