"""UI-01b: the dashboard is drawn in place and loses its Needs-you block (design
docs/design/telegram-clean-chat-2026-11-11.md §6.1.2, §6.2; mock-ups 1 and 6).

What needs the operator lives in the pinned notifications panel as condition items that resolve themselves; the
dashboard keeps the state of production and is never sent fresh at the bottom (only the ordered rebuild sends a
new copy). A fake Bot API keeps ids, edits, pins and deletions; nothing calls Telegram."""
import json

import pytest

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


class FakeTelegram:
    def __init__(self):
        self.next_id, self.calls, self.messages, self.deleted, self.pinned = 100, [], {}, set(), []

    def __call__(self, method, timeout=30, **kw):
        data = dict(kw.get("data") or {})
        self.calls.append((method, data))
        if method == "sendMessage":
            self.next_id += 1
            self.messages[self.next_id] = data
            return {"message_id": self.next_id}
        if method.startswith("editMessage"):
            mid = int(data["message_id"])
            if mid in self.deleted or mid not in self.messages:
                raise RuntimeError("Telegram editMessageText failed: HTTP 400 Bad Request: message to edit not found")
            self.messages[mid] = {**self.messages[mid], **data}
            return {"message_id": mid}
        if method == "deleteMessage":
            self.deleted.add(int(data["message_id"]))
        if method == "deleteMessages":   # the re-post deletes the old copies in one call (UI-01f)
            self.deleted.update(int(m) for m in json.loads(data["message_ids"]))
        if method == "pinChatMessage":
            self.pinned.append(int(data["message_id"]))
        return True

    def sends(self):
        return [d for m, d in self.calls if m == "sendMessage"]


def make_bot(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    fake = FakeTelegram()
    monkeypatch.setattr(bot, "_api", fake)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    monkeypatch.setattr(bot, "_delete_soon", bot.delete_message)
    return bot, fake


def notes():
    from src import notifications
    return notifications


def conditions():
    from src import notice_conditions
    return notice_conditions


def a_pending_review(db, tmp_path, run_id="rv1", expires=None):
    """Each of a topic of its own while there is one: an older version of a topic is overtaken by the newer (rc99)."""
    topics = [t["id"] for t in db.list_all_topics()]
    with db._conn() as conn:
        made = {r[0] for r in conn.execute("SELECT topic_id FROM runs")}
    topic = next((t for t in topics if t not in made), topics[0])
    db.create_run(run_id, topic)
    (tmp_path / f"{run_id}.mp4").write_bytes(b"x")
    db.update_run(run_id, "pending_approval", master_video_path=tmp_path / f"{run_id}.mp4",
                  script_payload={"title": f"Title {run_id}", "topic_id": topic})
    db.record_approval(run_id, topic, message_id=None)
    if expires:
        with db._conn() as conn:
            conn.execute("UPDATE approvals SET expires_at = ? WHERE run_id = ?", (expires, run_id))
    return run_id


def open_by_key(db, prefix):
    return [i for i in notes().open_items(db) if i["dedupe_key"].startswith(prefix)]


def counted_now(db):
    """The queued topics' photo sets counted here and now, as a renderer that has been up a while has them: a tick's
    ready_pools(wait=0) then answers at once and starts no background count (QF-137). Returns how many are ready."""
    from src import control
    return control.ready_pools(db, [t for t in db.list_all_topics() if t.get("status") == "queued"])


def counter_finished(timeout=30):
    """Until the background photo-set count has ended (its thread joined)."""
    import threading
    import time

    from src import control
    deadline = time.monotonic() + timeout
    for thread in [t for t in threading.enumerate() if t.name == "photo-set-count"]:
        thread.join(max(0.0, deadline - time.monotonic()))
    assert not control.counting(), "the photo-set count did not finish"


# ------------------------------------------------------------------ the dashboard loses its Needs-you block
def test_the_dashboard_keeps_production_and_drops_needs_you(db, tmp_path):
    from src.control import dashboard_text_and_buttons
    run = a_pending_review(db, tmp_path)
    text, buttons = dashboard_text_and_buttons(db, "Thu 09:00", assets_dir=tmp_path)
    assert "<b>Needs you</b>" not in text and "<b>1 review needs you</b>" in text and "Last review" not in text
    assert buttons[0] == [{"text": "🎬 Open the review", "callback_data": f"rvshow:{db.run_key(run)}",
                           "style": "primary"}]
    flat = [b["text"] for row in buttons for b in row]
    assert not any(t.startswith(("🧭 Proposals", "🚀 Post for real", "🔁 ", "📰 Weekly")) for t in flat)


def test_the_switch_off_keeps_the_earlier_dashboard(db, tmp_path, monkeypatch):
    from src.control import dashboard_text_and_buttons
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    a_pending_review(db, tmp_path)
    text, _ = dashboard_text_and_buttons(db, "Thu 09:00", assets_dir=tmp_path)
    assert "<b>Needs you</b>" in text


# ------------------------------------------------------------------ condition items
def test_a_pending_review_is_a_needs_you_item_that_resolves_itself(db, tmp_path):
    run = a_pending_review(db, tmp_path, expires=1_900_000_000.0)
    counts = conditions().sync(db)
    assert counts["added"] >= 1
    [item] = open_by_key(db, "cond:reviews")
    assert item["section"] == "needs" and item["title"] == "Review ready" and item["emoji"] == "🎬"
    assert item["actions"] == [{"text": "🎬 Open the review", "callback_data": f"rvshow:{db.run_key(run)}"}]
    # its short name and run head it (rc-notehead); the long label is said nowhere (D-01)
    assert (item["body"] == "" and item["due_at"] == 1_900_000_000.0 and item["subject"] == db.run_name(run)
            and item["run_id"] == run)
    assert db.run_label(run) not in item["body"]
    assert notes().pending_pushes(db) and notes().pending_pushes(db)[0]["alert"].startswith("Review ready · ")
    # no Dismiss on a condition: it resolves itself
    notes().set_view(db, 1, item["id"], 1)
    _, rows = notes().render(db)
    assert [b["text"] for b in rows[0]] == ["🎬 Open the review"]   # its action only: no Dismiss, and no Later (H2)
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision = 'approved' WHERE run_id = ?", (run,))
    conditions().sync(db)
    assert open_by_key(db, "cond:reviews") == [] and notes().get(db, item["id"])["state"] == "resolved"


def test_an_unchanged_condition_writes_nothing_and_a_new_review_rings_again(db, tmp_path):
    assert counted_now(db) == 0   # no count finishes between the syncs and changes the panel (QF-137)
    a_pending_review(db, tmp_path, "rv1", expires=1_900_000_000.0)
    conditions().sync(db)
    notes().clear_pushes(db, [i["id"] for i in notes().pending_pushes(db)])
    rev = notes().revision(db)
    conditions().sync(db)
    assert notes().revision(db) == rev                       # nothing changed: no redraw
    a_pending_review(db, tmp_path, "rv2", expires=1_900_000_100.0)
    conditions().sync(db)
    [item] = open_by_key(db, "cond:reviews")
    assert item["title"] == "2 reviews for you" and item["cond_count"] == 2
    assert [i["id"] for i in notes().pending_pushes(db)] == [item["id"]]   # the count rose: it rings


def test_the_late_failure_item_carries_re_render_and_details(db, tmp_path, monkeypatch):
    from src import control
    topic = db.list_all_topics()[0]["id"]
    db.create_run("late1", topic)
    db.update_run("late1", "failed", error="RuntimeError: the voiceover timed out", master_video_path=tmp_path / "m.mp4")
    monkeypatch.setattr(control, "_worth_resuming", lambda r: True)
    conditions().sync(db)
    [item] = open_by_key(db, "cond:late:")
    assert item["section"] == "needs" and item["run_id"] == "late1"
    assert [a["text"] for a in item["actions"]] == ["Re-render", "Details"]
    assert item["actions"][0]["callback_data"] == f"rerender:{db.run_key('late1')}"
    assert "voiceover timed out" in item["body"]


def test_an_empty_queue_and_account_problems_are_needs_you_items(db, tmp_path, monkeypatch):
    from src import accounts
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'published'")
    monkeypatch.setattr(accounts, "cached", lambda db_: {"problems": ["Instagram token expired"]})
    conditions().sync(db)
    [queue] = open_by_key(db, "cond:empty-queue")
    assert [a["callback_data"] for a in queue["actions"]] == ["cideas:", "qrefresh:"]
    [acct] = open_by_key(db, "cond:accounts")
    assert "Instagram token expired" in acct["body"] and acct["actions"][0]["callback_data"] == "caccounts:"


def test_a_dismissed_info_condition_stays_dismissed_until_it_changes(db, monkeypatch):
    from src import improve
    ready = [{"id": "p1", "tier": "prompt", "change": {"rule": "Never one."}, "status": "ready"}]
    monkeypatch.setattr(improve, "proposals", lambda db_, status=None: list(ready))
    conditions().sync(db)
    [item] = open_by_key(db, "cond:proposals")
    assert item["section"] == "info" and item["actions"] == [{"text": "🧭 Yes or no", "callback_data": "impinfo:p1"}]
    notes().dismiss_all_info(db)
    conditions().sync(db)
    assert open_by_key(db, "cond:proposals") == []
    ready.append({"id": "p2", "tier": "prompt", "change": {"rule": "Never two."}, "status": "ready"})
    conditions().sync(db)
    assert len(open_by_key(db, "cond:proposals")) == 1


def test_a_run_failure_item_resolves_once_the_run_is_made_again(db):
    topic = db.list_all_topics()[0]["id"]
    db.create_run("f1", topic)
    db.update_run("f1", "failed", error="x")
    notes().post(db, "needs", "fail:f1", "Run failed", run="f1")
    conditions().sync(db)
    assert len(open_by_key(db, "fail:f1")) == 1
    db.update_run("f1", "producing")
    conditions().sync(db)
    assert open_by_key(db, "fail:f1") == []


# ------------------------------------------------------------------ never sent fresh
def test_fresh_dashboard_requests_are_drawn_in_place(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.notice_conditions.current", lambda db_: [])
    first = bot.show_dashboard()
    notes_id = int(db.get_telegram_card("layout:notifications")["message_id"])
    assert notes_id < first                                  # the pinned panel first, the dashboard under it
    fake.calls.clear()
    for text in ("⏳ <b>Working…</b>", "🤔 I don't know <code>/x</code>.", "Upload cancelled."):
        assert bot.show_dashboard(text, [[{"text": "❓ Help", "callback_data": "chelp:Everyday"}]], fresh=True) == first
    assert fake.sends() == [] and int(db.get_setting("telegram_dashboard_id")) == first
    assert bot._typed_panel()[0] == first and fake.sends() == []


def test_start_posts_the_layout_again_in_order_and_deletes_the_old_copies(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.notice_conditions.current", lambda db_: [])
    old_dash = bot.show_dashboard()
    old_notes = int(db.get_telegram_card("layout:notifications")["message_id"])
    bot._process_update({"update_id": 9, "message": {"message_id": 500, "text": "/start", "chat": {"id": 100},
                                                     "from": {"id": 7}, "date": 4_000_000_000}}, lambda *a: "")
    new_notes = int(db.get_telegram_card("layout:notifications")["message_id"])
    new_dash = int(db.get_setting("telegram_dashboard_id"))
    assert old_notes < old_dash < new_notes < new_dash
    assert {old_notes, old_dash, 500} <= fake.deleted and fake.pinned[-1] == new_notes


def test_the_dashboard_goes_home_after_fifteen_idle_minutes(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.notice_conditions.current", lambda db_: [])
    dash = bot.show_dashboard()
    bot._panel_screen[dash] = "cposts:"
    bot._dashboard_touched = 1000.0
    assert not bot.dashboard_idle_tick(1000.0 + 14 * 60)
    assert bot.dashboard_idle_tick(1000.0 + 15 * 60)
    assert bot._panel_screen[dash] == "cdash:" and "Relic &amp; Riddle" in fake.messages[dash]["text"]
    bot._panel_screen[dash] = "upload:x"                     # a wizard mid-step waits 30 minutes
    bot._dashboard_touched = 5000.0
    assert not bot.dashboard_idle_tick(5000.0 + 20 * 60) and bot.dashboard_idle_tick(5000.0 + 30 * 60)


def test_a_job_that_ends_after_the_operator_moved_on_is_an_info_item(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.notice_conditions.current", lambda db_: [])
    dash = bot.show_dashboard()
    done = {}

    class Jobs:
        active: dict = {}  # noqa: RUF012 - a stand-in, read only

        def submit(self, pool, title, work, complete, resource, announce, waiting=None, **_):
            job = {"id": "j1", "state": "completed"}
            announce(job)
            bot._panel_revisions[dash] = bot._panel_revisions.get(dash, 0) + 5   # the operator tapped elsewhere
            done["delivered"] = complete(job, ("🖼 <b>Photo set</b>\nPyramids: 11 photos found.",
                                               [[{"text": "🖼 Open set", "callback_data": "imagehelp:pyr"}]]))
    bot.jobs = Jobs()
    monkeypatch.setattr(bot, "_background", lambda: None)
    fake.calls.clear()
    bot.start_operator_job("Photo search", lambda: None, resource="fetchimages:pyr", navigation=(dash, False, 0), late=True)
    assert done["delivered"] is True
    [item] = [i for i in notes().open_items(db) if i["dedupe_key"] == "job:j1"]
    assert item["section"] == "info" and item["title"] == "Photo search done"
    assert {"text": "🖼 Open set", "callback_data": "imagehelp:pyr"} in item["actions"]
    assert not [d for d in fake.sends() if "Pyramids" in d.get("text", "")]   # no message, no fresh dashboard


def test_a_screen_asked_for_from_an_older_card_is_drawn_in_the_dashboard(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.notice_conditions.current", lambda db_: [])
    dash = bot.show_dashboard()
    fake.messages[77] = {"text": "an older card"}
    fake.calls.clear()
    assert bot.show_navigation_panel(77, "🗓 <b>Posting</b>", [[{"text": "x", "callback_data": "cposts:"}]])
    edits = [d for m, d in fake.calls if m == "editMessageText"]
    assert [int(d["message_id"]) for d in edits] == [dash] and fake.sends() == []
    assert int(db.get_setting("telegram_dashboard_id")) == dash


# ------------------------------------------------------------------ round 2: one lock order, the renderer alone sends
class BlockingTelegram(FakeTelegram):
    """The fake Bot API whose first panel send waits until the test lets it go (a slow Telegram)."""

    def __init__(self):
        super().__init__()
        import threading
        self.entered, self.go = threading.Event(), threading.Event()
        self.blocked = False

    def __call__(self, method, timeout=30, **kw):
        data = dict(kw.get("data") or {})
        if method == "sendMessage" and str(data.get("text", "")).startswith("🔔") and not self.blocked:
            self.blocked = True
            self.entered.set()
            self.go.wait(10)
        return super().__call__(method, timeout, **kw)


def test_a_dashboard_drawn_during_a_layout_rebuild_never_deadlocks(db, monkeypatch):
    """Review blocking 1: thread A rebuilds the layout (blocked in its sendMessage), thread B draws the dashboard
    with the panel missing (a Telegram "Clear history"). Both finish; the panel is sent once and pinned, the
    dashboard sits under it."""
    import threading

    from src.telegram_layout import drop_slot, slot_message
    bot, _ = make_bot(db, monkeypatch)
    fake = BlockingTelegram()
    fake.blocked = True                      # the first layout is posted without waiting
    monkeypatch.setattr(bot, "_api", fake)
    bot.show_dashboard("🏛️ <b>Dashboard</b>", [[{"text": "x", "callback_data": "cdash:"}]])
    drop_slot(db, "notifications")           # the panel is gone, and the dashboard with it
    fake.deleted.add(int(db.get_setting("telegram_dashboard_id")))
    panels_before = sum(1 for d in fake.sends() if d["text"].startswith("🔔"))
    fake.blocked = False
    a = threading.Thread(target=bot.layout.rebuild, daemon=True)
    b = threading.Thread(target=lambda: bot.show_dashboard("🏛️ <b>Dashboard</b> again",
                                                           [[{"text": "x", "callback_data": "cdash:"}]]), daemon=True)
    a.start()
    assert fake.entered.wait(60)
    b.start()
    b.join(0.5)
    fake.go.set()
    a.join(60)
    b.join(60)
    assert not a.is_alive() and not b.is_alive(), "the dashboard and the layout waited on each other"
    panel = slot_message(db, "notifications")
    dashboard = int(db.get_setting("telegram_dashboard_id"))
    assert panel and dashboard > panel
    assert sum(1 for d in fake.sends() if d["text"].startswith("🔔")) == panels_before + 1   # one panel, not two
    assert fake.messages[dashboard]["text"].startswith("🏛️ <b>Dashboard</b> again")


def test_the_layout_never_draws_the_dashboard_while_holding_its_own_lock(db, monkeypatch):
    """The lock order, checked where it can break: a tick with the panel missing, an edit that finds it gone,
    and a tap on the panel; show_dashboard is never entered while Layout._lock is held by the caller."""
    from src.telegram_layout import drop_slot, slot_message
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(conditions(), "current", lambda db_: [])
    held = []
    real = bot.show_dashboard

    def watched(*a, **k):
        held.append(bot.layout._lock._is_owned())
        return real(*a, **k)
    monkeypatch.setattr(bot, "show_dashboard", watched)
    real("🏛️ <b>Dashboard</b>", [[{"text": "x", "callback_data": "cdash:"}]])
    bot.layout.tick(force=True)                         # the panel made, the dashboard re-sent under it
    first = slot_message(db, "notifications")
    fake.deleted.add(first)                             # gone: the next edit finds it missing
    notes().post(db, notes().NEEDS, "k", "Something", now=1.0)
    bot.layout.tick(force=True)
    assert slot_message(db, "notifications") not in (None, first)
    drop_slot(db, "notifications")
    bot.layout.tick(force=True)
    notes().post(db, notes().INFO, "i", "Info", now=2.0)
    fake.deleted.add(slot_message(db, "notifications"))
    bot._notifications_tap({"id": "cq1", "from": {"id": 7}, "message": {"message_id": 1, "chat": {"id": 100}},
                            "data": "np:1"}, None)
    # UI-01f: the re-post sends the dashboard's copy itself, so the layout never enters show_dashboard at all;
    # the dashboard is still sent again under the new panel
    assert not any(held), held
    assert int(db.get_setting("telegram_dashboard_id")) > slot_message(db, "notifications")


def test_only_the_renderer_sends_the_panel(db, monkeypatch):
    """Design §5.4: another process holds the renderer lease, so this one never sends a notifications panel (nor,
    since UI-01f, a dashboard) of its own."""
    from src import telegram_layout
    bot, fake = make_bot(db, monkeypatch)
    assert telegram_layout.acquire(db, owner="the-daemon")
    assert bot.layout.ensure() is None and bot.layout.rebuild() is None
    bot.show_dashboard("🏛️ <b>Dashboard</b>", [[{"text": "x", "callback_data": "cdash:"}]])
    assert telegram_layout.slot_message(db, "notifications") is None
    # UI-01f: nor a dashboard: it asks the renderer to draw it (design §5.4, only the renderer sends layout messages)
    assert fake.sends() == [] and "Dashboard" in db.get_setting(bot.DASHBOARD_ASK_KEY)


def test_the_weekly_digest_arrives_silently(db, monkeypatch):
    """Review blocking 2: info items arrive silently. The digest is a line in What happened (rc92), and
    nothing rings: no nudge, no push alert. The photo sets are counted before the first tick (QF-137): no count
    finishes between the two ticks, so every send after the first tick would be the digest's."""
    from src import control
    bot, fake = make_bot(db, monkeypatch)
    nudged = []
    monkeypatch.setattr(bot, "nudge", lambda text: nudged.append(text))
    monkeypatch.setattr(control, "weekly_digest", lambda db_: {"label": "Week 45"})
    assert counted_now(db) == 0
    bot.layout.tick(force=True)
    assert [i["title"] for i in open_by_key(db, "cond:low-queue")] == ["The queue is running empty"]
    assert notes().pending_pushes(db) == []
    sent_before = len(fake.sends())
    conditions().announce_digest(db, bot)
    bot.layout.tick(force=True)
    assert not control.counting()                                 # nothing was counted in the background
    digest = [i for i in notes().recent(db) if i["dedupe_key"] == "digest-ready"]   # rc92: a line in What happened
    assert len(digest) == 1 and digest[0]["title"] == "The weekly report is ready" and "Week 45" in digest[0]["body"]
    assert not open_by_key(db, "digest-ready")
    assert nudged == [] and len(fake.sends()) == sent_before      # nothing sent: no nudge, no alert
    assert notes().pending_pushes(db) == []                       # nor an alert held back by the one-a-minute gap
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    conditions().announce_digest(db, bot)
    assert nudged == ["🔔 Dashboard updated: this week's digest is ready."]   # the earlier chat as it was


def test_a_photo_count_that_finishes_between_ticks_and_the_digest_stay_silent(db, monkeypatch):
    """QF-137: the other outcome, held deterministically. While the sets are being counted the ticks keep the photo
    item as it was (none here) and the digest arrives silently; once the count has finished, the next tick posts
    "The queue is running empty" and rings once, and a later tick rings nothing again."""
    import threading

    from src import control
    gate = threading.Event()

    def pool_readiness(topic_id, assets_dir=None, beats=None):   # what control's count reads
        assert gate.wait(30), "the count was never let go"
        return {"ready": False, "pending": False, "usable": 0, "need": 9, "unchecked_usable": 0, "rights_short": False}
    monkeypatch.setattr("src.asset_pipeline.pool_readiness", pool_readiness)
    bot, fake = make_bot(db, monkeypatch)
    nudged = []
    monkeypatch.setattr(bot, "nudge", lambda text: nudged.append(text))
    monkeypatch.setattr(control, "weekly_digest", lambda db_: {"label": "Week 45"})
    bot.layout.tick(force=True)                                   # starts the count; the sets are not known yet
    assert control.counting() and open_by_key(db, "cond:low-queue") == []
    sent_before = len(fake.sends())
    conditions().announce_digest(db, bot)
    bot.layout.tick(force=True)
    assert control.counting() and open_by_key(db, "cond:low-queue") == []   # still counting: it stays as it was
    assert not open_by_key(db, "digest-ready") and notes().has_key(db, "digest-ready")   # rc92: What happened
    assert nudged == [] and len(fake.sends()) == sent_before and notes().pending_pushes(db) == []
    gate.set()
    counter_finished()
    bot.layout.tick(force=True)                                   # the count has finished: the item, and one alert
    [photos] = open_by_key(db, "cond:low-queue")
    assert (photos["section"], photos["title"], photos["body"]) == (
        "needs", "The queue is running empty", "No topic is ready to be made. One episode is made a day. "
        "Queue says what each waiting topic needs.")
    assert [d["text"] for d in fake.sends()[sent_before:]] == ["🔔 The queue is running empty"]
    bot.layout.tick(force=True)
    assert len(fake.sends()) == sent_before + 1 and nudged == []  # rung once, not again
    assert notes().pending_pushes(db) == []                       # nor waiting to ring behind the one-a-minute gap


@pytest.mark.parametrize("condition_first", [True, False])
def test_a_failure_said_by_main_and_the_late_failure_condition_are_one_item(db, tmp_path, monkeypatch, condition_first):
    """Review non-blocking (UI-01c blocking 1 starts here): main.py's "❌ Run failed" item fail:<run> and the
    late-failure condition for the same run are one Needs-you item, with the real conditions and either order."""
    import main
    from src import control
    bot, _fake = make_bot(db, monkeypatch)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("late2", topic)
    db.update_run("late2", "failed", error="RuntimeError: the voiceover timed out")
    monkeypatch.setattr(control, "_worth_resuming", lambda r: True)
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db, coordinator.telegram_bot = db, bot
    if condition_first:
        conditions().sync(db)
        assert [i["dedupe_key"] for i in open_by_key(db, "cond:late:")] == ["cond:late:late2"]
    main._notice(coordinator, "❌ <b>Run failed</b>\n\n<b>Late</b>\n<blockquote expandable>timed out</blockquote>",
                 section="needs", key="fail:late2", run="late2", actions=notes().failure_actions(db, "late2"))
    conditions().sync(db)
    conditions().sync(db)
    mine = [i for i in notes().open_items(db) if "late2" in i["dedupe_key"]]
    assert [(i["dedupe_key"], i["section"], i["title"]) for i in mine] == [("fail:late2", "needs", "Run failed")]
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM notifications WHERE dedupe_key LIKE '%late2'").fetchone()[0] == 1
    notes().close_key(db, "fail:late2", notes().DISMISSED)       # dismissed: the condition does not bring it back
    conditions().sync(db)
    assert [i for i in notes().open_items(db) if "late2" in i["dedupe_key"]] == []


# ------------------------------------------------------------------ round 3: a typed wizard opens in the dashboard
@pytest.mark.parametrize("typed", ["/photos {topic} upload", "/photos upload {topic}"])
def test_a_typed_photos_upload_opens_its_wizard_in_the_dashboard(db, monkeypatch, typed):
    """Review 2 (UI-01b blocking 1): the typed subcommand sent "Preparing image upload…" as a new message under the
    dashboard and ran the wizard there. Design §6.2 / §10.1: the upload wizard is drawn in the dashboard."""
    import time
    bot, fake = make_bot(db, monkeypatch)
    dashboard = bot.show_dashboard()
    topic = db.list_all_topics()[0]["id"]
    before = set(fake.messages)
    fake.messages[900] = {"text": "typed"}
    bot._process_update({"update_id": 900, "message": {"message_id": 900, "chat": {"id": 100}, "from": {"id": 7},
                                                       "date": int(time.time()), "text": typed.format(topic=topic)}},
                        lambda a, b: "ok")
    assert sorted(set(fake.messages) - before - {900}) == []          # no message of its own
    state = bot.image_wizard().load(100, 7)
    assert state and state["message_id"] == dashboard and state["stage"] == "file"
    assert "Upload" in fake.messages[dashboard]["text"]
    assert bot._panel_screen.get(dashboard, "").startswith("upload:")  # the wizard's 30-minute return home
