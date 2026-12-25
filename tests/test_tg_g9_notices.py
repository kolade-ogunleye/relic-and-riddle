"""Telegram G9 (release-gate rows): the notifications panel's conditions and notices.

QF-188: tied or absent review deadlines never abort the condition scan; a failed read keeps the condition's last known
item; a fresh or failed scan never lets the pin say "All clear"; a newly available button is refreshed without ringing.
QF-185: unrelated notices never share a key, so none overwrites another's retained record; an aggregate keeps its
members. QF-200: bulk Dismiss all info / Undo act on the exact items they were shown for; Restore never reopens a
superseded item; one open item per key; an old "Approved" never stands beside "Posted".

A fake Bot API keeps ids, edits and pins; nothing calls Telegram."""
import json

import pytest
from test_ui01b_dashboard_in_place import a_pending_review, counted_now
from test_ui01f_repost import Chat

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def notes():
    from src import notifications
    return notifications


def conditions():
    from src import notice_conditions
    return notice_conditions


def real_bot(db, monkeypatch):
    """The bot with its real renderer and the REAL condition scan (no stand-in): its first tick is a fresh pin."""
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    chat = Chat()
    monkeypatch.setattr(bot, "_api", chat)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    monkeypatch.setattr(bot, "_delete_soon", bot.delete_message)
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    bot.layout.repost.sleep = lambda s: None
    return bot, chat


def pin(bot, chat):
    """The renderer's next round, and the pinned panel's text as the chat shows it."""
    from src.telegram_layout import slot_message
    bot.layout._heartbeat = 0.0
    bot.layout.tick(force=True)
    return notes().plain(chat.messages[slot_message(bot.db, "notifications")]["text"])


def open_by_key(db, prefix):
    return [i for i in notes().open_items(db) if i["dedupe_key"].startswith(prefix)]


# ------------------------------------------------------------------ QF-188
@pytest.mark.parametrize("deadline", [1_900_000_000.0, None], ids=["tied", "absent"])
def test_qf188_two_reviews_with_the_same_or_no_deadline_are_both_listed_on_a_fresh_pin(db, tmp_path, monkeypatch,
                                                                                       deadline):
    a_pending_review(db, tmp_path, "rvA", expires=deadline)
    a_pending_review(db, tmp_path, "rvB", expires=deadline)
    if deadline is None:   # review: record_approval writes a deadline; [absent] means none at all
        with db._conn() as conn:
            conn.execute("UPDATE approvals SET expires_at = NULL WHERE run_id IN ('rvA', 'rvB')")
    assert all(conditions()._approval_closes(db, r) == deadline for r in ("rvA", "rvB"))
    bot, chat = real_bot(db, monkeypatch)
    text = pin(bot, chat)
    assert "All clear" not in text and "Checks incomplete" not in text
    assert "2 need you" in text or "1 needs you" in text   # the reviews item (plus any other condition) is counted
    [item] = open_by_key(db, "cond:reviews")
    assert item["title"] == "Reviews for you" and item["subject"] == "2" and item["cond_count"] == 2
    names = [db.run_label("rvA"), db.run_label("rvB")]
    assert all(n in notes().plain(item["body"]) for n in names)
    assert notes().checks(db) == "ok"


def test_qf188_a_failed_first_scan_says_checks_incomplete_never_all_clear(db, tmp_path, monkeypatch):
    a_pending_review(db, tmp_path, "rvA")
    bot, chat = real_bot(db, monkeypatch)

    real, broken = db.list_pending_approvals, {"now": True}

    def reads():
        if broken["now"]:
            raise RuntimeError("database is locked")
        return real()
    monkeypatch.setattr(db, "list_pending_approvals", reads)
    text = pin(bot, chat)
    assert "All clear" not in text and "Nothing needs you, and there is nothing new" not in text
    # an empty panel says "Checks incomplete"; one with another condition (photo sets) says it beside the counts
    assert text.startswith("🔔 Checks incomplete") or any(
        ln.endswith("· checks incomplete") for ln in text.splitlines()[:2])
    assert notes().checks(db) == "failed"
    broken["now"] = False   # the read works again: the next round lists the review and the header claims no gap
    text = pin(bot, chat)
    assert open_by_key(db, "cond:reviews") and "checks incomplete" not in text.lower()


def test_qf188_a_whole_scan_that_raises_says_checks_incomplete(db, monkeypatch):
    bot, chat = real_bot(db, monkeypatch)

    def broken(db_):
        raise RuntimeError("the database is busy")
    monkeypatch.setattr(conditions(), "current", broken)
    text = pin(bot, chat)
    assert text.startswith("🔔 Checks incomplete") and "All clear" not in text


def test_qf188_a_failed_proposal_read_keeps_its_item_and_the_other_conditions(db, tmp_path, monkeypatch):
    from src import improve
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    ready = [{"id": "p1", "title": "Rule 1", "status": "ready"}]
    monkeypatch.setattr(improve, "proposals", lambda db_, status=None: ready)
    conditions().sync(db)
    [proposal] = open_by_key(db, "cond:proposals")

    def broken(db_, status=None):
        raise OSError("the improvement ledger could not be read")
    monkeypatch.setattr(improve, "proposals", broken)
    conditions().sync(db)
    assert [i["id"] for i in open_by_key(db, "cond:proposals")] == [proposal["id"]]   # preserved, not resolved
    assert notes().get(db, proposal["id"])["state"] == "open"
    assert open_by_key(db, "cond:reviews")                                          # the others still read
    assert notes().checks(db) == "failed"
    text, _ = notes().render(db)
    assert "checks incomplete" in notes().plain(text)                               # said beside the counts


def test_qf188_a_failed_read_of_a_per_run_condition_keeps_every_item_under_its_prefix(db, monkeypatch):
    from src import control
    topic = db.list_all_topics()[0]["id"]
    db.create_run("late1", topic)
    db.update_run("late1", "failed", error="RuntimeError: x", master_video_path="m.mp4")
    monkeypatch.setattr(control, "_worth_resuming", lambda r: True)
    conditions().sync(db)
    [late] = open_by_key(db, "cond:late:")

    def broken(db_):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(control, "rerenderable", broken)
    conditions().sync(db)
    assert notes().get(db, late["id"])["state"] == "open"


def test_qf188_a_newly_available_show_reviews_button_is_refreshed_without_ringing(db, tmp_path):
    from src.telegram_layout import put_slot
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    conditions().sync(db, now=1_000.0)
    [item] = open_by_key(db, "cond:reviews")
    assert item["actions"] == [{"text": "🎬 Reviews", "callback_data": "creviews:"}]
    notes().clear_pushes(db, [i["id"] for i in notes().pending_pushes(db)])
    put_slot(db, "review", 4242)                  # the review panel is now in the chat
    counts = conditions().sync(db, now=2_000.0)
    [after] = open_by_key(db, "cond:reviews")
    assert after["id"] == item["id"] and counts["updated"] >= 1
    assert after["actions"] == [{"text": "🎬 Show reviews", "callback_data": "rvshow:"}]
    assert item["id"] not in [i["id"] for i in notes().pending_pushes(db)]   # a button change alone never rings
    assert after["updated_at"] == item["updated_at"]   # nor moves the item up the list


def test_qf188_an_unchanged_condition_still_writes_nothing(db, tmp_path):
    counted_now(db)   # no photo count finishes between the syncs (QF-137)
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    conditions().sync(db)
    rev = notes().revision(db)
    conditions().sync(db)
    assert notes().revision(db) == rev


def test_qf188_the_header_rule(db):
    n = notes()
    assert n.render(db)[0].startswith("🔔 <b>Checks incomplete</b>")          # no scan finished yet
    n.set_checks(db, False)
    assert n.render(db)[0].startswith("🔔 <b>Checks incomplete</b>")
    n.set_checks(db, True)
    assert n.render(db)[0].startswith("🔔 <b>All clear</b>")
    assert n.needs_header(2, checked="failed") == "🔔 <b>2 need you</b> · checks incomplete"
    assert n.needs_header(2, checked="") == "🔔 <b>2 need you</b>"
    n.post(db, n.INFO, "i", "Info", "x")
    assert json.dumps(n.plain(n.render(db)[0])) == json.dumps("🔔 Nothing needs you\n\nCan wait\nInfo")


# ------------------------------------------------------------------ QF-185
def _coordinator(db, tmp_path, monkeypatch):
    from test_qf127_voice_licence_gate import held_coordinator
    coord, _posted = held_coordinator(db, tmp_path, monkeypatch)
    return coord


def _rows(db, prefix):
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE dedupe_key LIKE ? ORDER BY id",
                            (prefix + "%",)).fetchall()
    return [notes()._row(r) for r in rows]


def test_qf185_a_release_refusal_and_the_weekly_policy_report_are_two_records(db, tmp_path, monkeypatch):
    import main
    bot, _chat = real_bot(db, monkeypatch)
    bot.notify("📜 <b>Weekly policy watch</b>\n\nNo platform changed its terms this week.", group="info",
               key="policy:weekly")
    receipt = tmp_path / "release.json"
    receipt.write_text(json.dumps({"tag": "v9.9.9-rc1", "outcome": "rejected", "running": "v9.9.8",
                                   "reason": "unsigned tag", "at": "2026-12-06T10:00:00Z"}), encoding="utf-8")
    monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
    assert main.announce_release(db, bot) is None
    [policy] = _rows(db, "policy:")
    assert "No platform changed its terms" in policy["body"]   # never overwritten; a line in What happened (rc92)
    [release] = _rows(db, "release:")
    assert release["id"] != policy["id"] and "v9.9.9-rc1" in notes().plain(release["title"] + release["body"])
    assert "unsigned tag" in release["body"]


def test_qf185_two_fact_starved_topics_are_two_records_each_with_its_own_cause(db, tmp_path, monkeypatch):
    from src.fact_sheet import FactStarvedTopicError
    coord = _coordinator(db, tmp_path, monkeypatch)

    def starve(topic, *a, **k):
        raise FactStarvedTopicError(f"only 2 verified facts for {topic['id']}")
    monkeypatch.setattr(coord, "_produce_and_publish", starve)
    # it advances through every topic, each fact-starved, until none is left; the last one ends the cycle as skipped
    # (TG-G11 QF-194: an empty queue after a fact-starved topic is said, not raised)
    res = coord.run_cycle("01_topic", auto_approve=False, dry_run=False, run_id="run_01_topic_s")
    assert res["status"] == "skipped" and res["reason"] == "fact_starved"
    starved = _rows(db, "fact-starved")   # rc92: the last one rings, those before it wait
    assert len(starved) >= 2                                   # the first topic and the one it advanced to
    assert len({r["dedupe_key"] for r in starved}) == len(starved)
    assert len({r["run_id"] for r in starved}) == len(starved)
    for row in starved:                                        # each keeps its own topic and its own cause
        topic = db.get_run(row["run_id"])["topic_id"]
        assert f"for {topic}" in row["body"] and int(row["count"]) == 1
        assert row["subject"]                                  # named by its topic on the list and on Notices


def test_qf185_demotion_and_skip_are_distinct_and_an_aggregate_keeps_its_members(db, tmp_path, monkeypatch):
    from src import asset_pipeline, topic_engine
    coord = _coordinator(db, tmp_path, monkeypatch)
    turn = {"thin": "01_topic"}

    def demote(ranked, *a, **k):
        thin = [t for t in ranked if t["id"] == turn["thin"]]
        return [t for t in ranked if t not in thin] + thin, [(t, f"only 3 photos for {t['id']}") for t in thin]

    def first(ranked, skipped=None):
        skipped.append((ranked[0], f"no usable photo for {ranked[0]['id']}"))
        return ranked[1]
    monkeypatch.setattr(topic_engine, "demote_thin", demote)
    monkeypatch.setattr(asset_pipeline, "first_ready", first)
    monkeypatch.setattr(db, "ranked_topics", lambda **k: [t for t in db.list_all_topics()])
    coord.run_cycle(None, auto_approve=False, dry_run=False, run_id="run_sel_1")
    [moved] = _rows(db, "photos-moved-back")
    [skipped] = _rows(db, "photos-skipped")
    assert "Topics moved back" in moved["title"] and "only 3 photos for 01_topic" in moved["body"]
    assert "Topics passed over" in skipped["title"] and "no usable photo for" in skipped["body"]
    turn["thin"] = "02_topic"                                  # a second demotion, of another topic
    coord.run_cycle(None, auto_approve=False, dry_run=False, run_id="run_sel_2")
    [moved] = _rows(db, "photos-moved-back")
    assert int(moved["count"]) == 2 and "only 3 photos for 02_topic" in moved["body"]
    assert len(moved["members"]) == 1 and "only 3 photos for 01_topic" in moved["members"][0]["body"]
    notes().set_view(db, 1, moved["id"], 1)
    page, _rows_ = notes().render(db)
    assert "Earlier (1):" in page and "only 3 photos for 01_topic" in page   # the member is inspectable
    assert len(page) < notes().TEXT_LIMIT


def test_qf185_a_replaced_item_keeps_no_members(db):
    n = notes()
    n.post(db, n.INFO, "digest:w", "Digest", "week 1")
    n.post(db, n.INFO, "digest:w", "Digest", "week 2")
    [row] = _rows(db, "digest:")
    assert row["members"] == [] and row["body"] == "week 2" and int(row["count"]) == 1


# ------------------------------------------------------------------ QF-200
def panel_bot(db, monkeypatch):
    from test_ui01a_notifications_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    bot.layout.ensure()
    return bot, fake


def shown_buttons(bot, fake):
    """The pinned panel's buttons as the chat shows them now (after the renderer drew what changed)."""
    from src.telegram_layout import slot_message
    bot.layout.redraw()
    message = fake.messages[slot_message(bot.db, "notifications")]
    return {b["text"]: b["callback_data"] for row in json.loads(message.get("reply_markup") or "{}").get(
        "inline_keyboard", []) for b in row}


def info_page(bot, fake):
    """The info list's buttons (Dismiss all info lives there since the phone layout, 2026-12-19), opened by its
    Info (N) button through the bot's real dispatch."""
    press(bot, fake, "np:i1")
    return shown_buttons(bot, fake)


TAP = iter(range(1, 10_000))


def press(bot, fake, data):
    """A tap through the bot's real polling and dispatch (poll_once over a getUpdates reply); returns its toast."""
    from src.telegram_layout import slot_message
    n = next(TAP)
    pending = [{"update_id": 1000 + n, "callback_query": {
        "id": f"g9-{n}", "data": data, "from": {"id": 7},
        "message": {"message_id": slot_message(bot.db, "notifications"), "chat": {"id": 100}}}}]

    def api(method, timeout=30, **kw):
        if method == "getUpdates":
            out, pending[:] = list(pending), []
            return out
        return fake(method, timeout, **kw)
    bot._api = api
    bot.layout.start = lambda: None
    bot.poll_once(lambda *a: "")
    bot._api = fake
    return [d.get("text") for m, d in fake.calls if m == "answerCallbackQuery"][-1]


def state_of(db, item_id):
    return notes().get(db, item_id)["state"]


def test_qf200_a_replayed_dismiss_all_never_touches_a_later_arrival_and_undo_restores_its_own_batch(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    a = n.post(db, n.INFO, "info-a", "Info A", "first")["id"]
    dismiss = info_page(bot, fake)["Dismiss all info"]
    assert dismiss.startswith("nall:") and len(dismiss.encode()) <= 64
    assert "1 info dismissed" in press(bot, fake, dismiss)
    undo = shown_buttons(bot, fake)["↩️ Undo info"]
    assert undo.startswith("nundo:") and len(undo.encode()) <= 64
    b = n.post(db, n.INFO, "info-b", "Info B", "arrived after")["id"]
    assert press(bot, fake, dismiss) == "That dismissal was already handled."      # the replay
    assert state_of(db, a) == "dismissed" and state_of(db, b) == "open"
    assert press(bot, fake, undo) == "Restored"                                   # the original Undo: A only
    assert state_of(db, a) == "open" and state_of(db, b) == "open"
    assert press(bot, fake, undo) == "Already undone"                              # its replay
    assert state_of(db, a) == "open" and state_of(db, b) == "open"


def test_qf200_a_dismiss_all_drawn_before_an_arrival_dismisses_nothing(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    a = n.post(db, n.INFO, "info-a", "Info A", "shown")["id"]
    dismiss = info_page(bot, fake)["Dismiss all info"]
    b = n.post(db, n.INFO, "info-b", "Info B", "not yet drawn")["id"]   # arrives before the panel is redrawn
    assert press(bot, fake, dismiss).startswith("The list changed since it was drawn: nothing was dismissed")
    assert state_of(db, a) == "open" and state_of(db, b) == "open"
    assert press(bot, fake, "nall").startswith("The list changed")     # a button drawn before QF-200 likewise
    assert state_of(db, a) == "open" and state_of(db, b) == "open"


def test_qf200_an_undo_for_an_earlier_dismissal_restores_nothing(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    a = n.post(db, n.INFO, "info-a", "Info A", "first")["id"]
    press(bot, fake, info_page(bot, fake)["Dismiss all info"])
    first_undo = shown_buttons(bot, fake)["↩️ Undo info"]
    b = n.post(db, n.INFO, "info-b", "Info B", "second")["id"]
    from src import control
    control.notices_screen(db, "clear")   # /alerts clear while the first Undo is still live: a second batch
    assert state_of(db, b) == "dismissed"
    assert press(bot, fake, first_undo) == "That Undo was for an earlier dismissal: nothing changed."
    assert state_of(db, a) == "dismissed" and state_of(db, b) == "dismissed"


def test_qf200_undo_never_puts_an_old_approved_beside_posted(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    old = n.post(db, n.INFO, "posted:r1", "Approved", "Posts Mon 18:00.\nUndo until 17:45.", subject="Petra",
                 actions=[{"text": "Undo approval", "callback_data": "rvua:r1"}], run="r1")["id"]
    press(bot, fake, info_page(bot, fake)["Dismiss all info"])
    undo = shown_buttons(bot, fake)["↩️ Undo info"]
    new = n.post(db, n.INFO, "posted:r1", "Published", "Facebook and Instagram.", subject="Petra", run="r1")["id"]
    assert new != old
    toast = press(bot, fake, undo)
    assert toast.startswith("Restored 0 of 1")
    current = [i for i in n.open_items(db) if i["dedupe_key"] == "posted:r1"]
    assert [i["id"] for i in current] == [new] and state_of(db, old) == "dismissed"   # one current item per key
    assert "Undo approval" not in shown_buttons(bot, fake)   # the panel as the chat shows it after the Undo
    assert "Approved" not in n.plain(n.render(db)[0])


def test_qf200_restore_reports_what_happened(db):
    from src import control
    n = notes()
    old = n.post(db, n.NEEDS, "preflight", "Run not started", "ffprobe missing")["id"]
    n.close(db, old, n.DISMISSED)
    new = n.post(db, n.NEEDS, "preflight", "Run not started", "disk full")["id"]
    text, rows = control.notices_screen(db, f"restore {old}")
    assert "A newer notice of the same kind replaced this one" in text
    assert state_of(db, old) == "dismissed" and [i["id"] for i in n.open_items(db)] == [new]
    assert not any(f"restore {old}" in b["callback_data"] for row in rows for b in row)   # history: no Restore
    # an info item while Needs you fills the panel: it stays out, and Notices says so
    info = n.post(db, n.INFO, "lone-info", "Some info", "x")["id"]
    n.close(db, info, n.DISMISSED)
    for k in range(n.KEEP):
        n.post(db, n.NEEDS, f"need-{k}", f"Need {k}", "y")
    text, _ = control.notices_screen(db, f"restore {info}")
    assert "The panel is full" in text and "Back in the panel" not in text
    assert state_of(db, info) == "dismissed"   # left as it was: it stays on Notices, restorable later
    assert n.restore(db, new) == n.ALREADY_OPEN
    n.close(db, new, n.DISMISSED)
    text, _ = control.notices_screen(db, f"restore {new}")
    assert "Back in the panel" in text and state_of(db, new) == "open"


def test_qf200_a_stale_tap_on_a_dismissed_item_says_dismissed_not_dealt_with(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    item = n.post(db, n.INFO, "info-a", "Info A", "x", actions=[{"text": "📊 Status", "callback_data": "cstat:"}])["id"]
    ref = n.action_ref({"callback_data": "cstat:"})
    n.close(db, item, n.DISMISSED)
    toast = press(bot, fake, f"n:{item}:{ref}")
    assert toast == n.GONE_WORDS[n.DISMISSED] and "dealt with" not in toast


# ------------------------------------------------------------------ review round 2
def test_qf188_r1_a_first_scan_that_raises_after_reading_still_draws_the_pin_and_runs_once(db, monkeypatch):
    import sqlite3
    bot, chat = real_bot(db, monkeypatch)
    calls = []
    real_sync = conditions().sync

    def counted(db_, now=None):
        calls.append(now)
        return real_sync(db_, now)

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(conditions(), "sync", counted)
    monkeypatch.setattr(conditions().notes, "post", locked)
    monkeypatch.setattr(conditions(), "current", lambda db_: [{
        "key": "cond:reviews", "section": "needs", "emoji": "🎬", "title": "Review waiting", "subject": "x",
        "body": "y", "count": 1, "actions": []}])
    from src.telegram_layout import slot_message
    for _ in range(3):   # three 1-second ticks: the pin is drawn every time, the failed first scan is not repeated
        bot.layout.tick()
    assert slot_message(db, "notifications")
    text = notes().plain(chat.messages[slot_message(db, "notifications")]["text"])
    assert text.startswith("🔔 Checks incomplete") and "All clear" not in text
    assert len(calls) == 1 and notes().checks(db) == "failed"


def test_qf200_r2_an_item_written_again_in_place_since_drawing_is_not_dismissed_by_the_old_button(db, monkeypatch):
    n = notes()
    bot, fake = panel_bot(db, monkeypatch)
    item = n.post(db, n.INFO, "photos-skipped", "Topics skipped", "• Topic 1: no usable photo", now=1_000.0)["id"]
    dismiss = info_page(bot, fake)["Dismiss all info"]
    again = n.post(db, n.INFO, "photos-skipped", "Topics skipped", "• Topic 2: no usable photo", now=2_000.0)["id"]
    assert again == item and int(n.get(db, item)["count"]) == 2     # a later occurrence folded into the open item
    assert press(bot, fake, dismiss).startswith("The list changed since it was drawn: nothing was dismissed")
    assert state_of(db, item) == "open"
    fresh = info_page(bot, fake)["Dismiss all info"]             # the redrawn button covers what is shown now
    assert fresh != dismiss and "1 info dismissed" in press(bot, fake, fresh)
    assert state_of(db, item) == "dismissed"
