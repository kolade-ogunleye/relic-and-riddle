"""The pinned notifications panel on a phone (design note DESIGN-PANEL-PHONE 2026-12-18, operator ruling 2026-12-19,
"APPROVED as grilled"): the top Needs-you item open with its own buttons, the others one line each, info and Later
folded, act-and-advance, the order rule, merging by subject, the pin strip, and the proposal receipts fix.

Each test is named for the point of the ruling it holds (p1 .. p10). The items are the production panel's of 18-19
Dec as the note's mock-up shows them (tests/panel_phone_data.py). Nothing here calls Telegram."""
import itertools
import json
import re
import sqlite3
import time

import pytest

from tests.panel_phone_data import DEADLINE, INFO, T0, post_all
from tests.test_ui01a_notifications_panel import make_bot, notes, tap

NOW = T0 + 600


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def render(db, now=NOW):
    return notes().render(db, now=now)


def lines_of(text):
    return [ln for ln in notes().plain(text).splitlines()]


def also_waiting(text):
    """The lines under "Also waiting", as shown."""
    plain = lines_of(text)
    if "Also waiting" not in "\n".join(plain):
        return []
    start = next(k for k, ln in enumerate(plain) if ln.startswith("Also waiting"))
    out = []
    for ln in plain[start + 1:]:
        if not ln.strip():
            break
        out.append(ln)
    return out


def cbs(rows):
    return [b["callback_data"] for row in rows for b in row]


def labels(rows):
    return [b["text"] for row in rows for b in row]


def phone_height(text, rows):
    """The panel's height on a phone at the largest text size, in text lines: each line wrapped at PHONE_COLS visible
    units, a blank line one, a folded quote its closed FOLDED_LINES, and each button row two lines (a button is
    about two lines tall)."""
    n = notes()
    height, quote = 0, None
    for raw in text.split("\n"):
        if "<blockquote expandable>" in raw:
            quote = 0
        shown = n.plain(raw)
        if quote is not None:
            quote += max(1, -(-n.tg_len(shown) // n.PHONE_COLS))
            if "</blockquote>" in raw:
                height += min(quote, n.FOLDED_LINES)
                quote = None
            continue
        height += max(1, -(-n.tg_len(shown) // n.PHONE_COLS)) if shown.strip() else 1
    return height + 2 * len(rows)


# ------------------------------------------------------------------ the render test at phone width
def test_phone_render_of_the_production_panel_fits_one_screen(db):
    """6 Needs-you items and 10 info (the production panel of 18-19 Dec): about 30 lines with its buttons, no list
    line wraps, and info never sits between Needs-you items."""
    n = notes()
    n.set_checks(db, True)
    post_all(db)
    text, rows = render(db)
    assert phone_height(text, rows) <= 30, (phone_height(text, rows), text)
    assert all(n.tg_len(ln) <= n.LIST_LINE for ln in also_waiting(text))
    plain = n.plain(text)
    assert "Also waiting" in plain and "ℹ️ 10 info" in plain
    assert plain.index("ℹ️ 10 info") > plain.index("Also waiting")   # folded under the list, never between
    for _, _, _, _, body in INFO:
        assert body not in plain
    assert all(len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64 for row in rows for b in row)


# ------------------------------------------------------------------ 1. the header
def test_p1_header_counts_need_you_and_says_which_one_is_open(db, monkeypatch):
    ids = post_all(db)
    text, _ = render(db)
    assert lines_of(text)[1] == "🔔 6 need you · 1 of 6"
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids['fail:run_hal']}")   # number 4
    text, _ = render(db, time.time())
    assert lines_of(text)[1] == "🔔 6 need you · 4 of 6"


# ------------------------------------------------------------------ 2. the top item open, with its real buttons
def test_p2_top_item_opens_in_full_with_its_real_buttons_only(db):
    n = notes()
    post_all(db)
    top = n.open_item(db, "post-failed:7")
    text, rows = render(db)
    assert n.plain(text).startswith("⏳ Carousel without a slot · Lycurgus Cup")
    assert "The Roman Cup That Shifts from Green to Red" in n.plain(text)   # its body, open
    own = [f"n:{top['id']}:{n.action_ref(a)}" for a in top["actions"]]
    assert cbs(rows[:2])[:2] == own
    assert labels(rows[:2]) == ["▶️ Post anyway", "Let it expire", "Dismiss", "Later"]   # no invented verb
    assert "Details" not in labels(rows[:2])


def test_p2_a_long_body_opens_on_six_phone_lines_and_pages_in_place(db, monkeypatch):
    n = notes()
    long_body = "\n".join(f"Step {k}: the uploader answered with an error the platform did not explain. " * 3
                          for k in range(40))
    item = n.post(db, n.NEEDS, "fail:long", "Run failed", long_body, emoji="❌", subject="Long one",
                  actions=[{"text": "Re-render", "callback_data": "rerender:9"}], now=T0)
    text, rows = render(db)
    block = text.split("\n\n")[1]
    opening = block.split("<blockquote")[0]
    assert n.phone_lines(opening) <= n.OPEN_LINES - n.FOLDED_LINES + 1   # the part counter, then the opening
    assert "<blockquote expandable>" in block and "Part 1 of " in n.plain(block)
    step = next(b for row in rows for b in row if b["text"].startswith("Part 2"))
    assert step["callback_data"] == f"n:{item['id']}:p2"
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, step["callback_data"])
    text, rows = render(db, time.time())
    assert "Part 2 of " in n.plain(text) and n.plain(text).startswith("❌ Run failed · Long one")


# ------------------------------------------------------------------ 3. Also waiting
def test_p3_also_waiting_one_line_each_numbered_with_number_buttons(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    text, rows = render(db)
    lines = also_waiting(text)
    assert [ln.split(".")[0] for ln in lines] == ["2", "3", "4", "5", "6"]
    assert all(n.tg_len(ln) <= 32 for ln in lines)
    numbers = next(row for row in rows if [b["text"] for b in row] == ["2", "3", "4", "5", "6"])
    assert numbers[2]["callback_data"] == f"n:{ids['fail:run_hal']}"
    assert not any(b["text"] in ("◀", "▶") for row in rows for b in row)   # 6 entries: no arrows
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.ensure()
    sent = len(fake.sends())
    tap(bot, numbers[2]["callback_data"])
    assert len(fake.sends()) == sent                                       # the same message, edited
    text, _ = render(db, time.time())
    assert n.plain(text).startswith("❌ Run failed · Hal Saflieni Hypogeum")
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["1", "2", "3", "5", "6"]


def test_p3_arrows_only_past_seven_entries(db, monkeypatch):
    n = notes()
    for k in range(7):
        n.post(db, n.NEEDS, f"k{k}", f"Thing {k}", "x", subject=f"Topic {k}", now=T0 + k)
    _, rows = render(db)
    assert not any(b["text"] in ("◀", "▶") for row in rows for b in row)
    for k in range(7, 9):
        n.post(db, n.NEEDS, f"k{k}", f"Thing {k}", "x", subject=f"Topic {k}", now=T0 + k)
    text, rows = render(db)
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["2", "3", "4", "5", "6", "7"]
    pager = next(row for row in rows if any(b["text"] == "▶" for b in row))
    assert [b["text"] for b in pager] == ["▶"] and pager[0]["callback_data"] == "np:2"
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:2")
    text, rows = render(db, time.time())
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["8", "9"]
    assert lines_of(text)[1] == "🔔 9 need you · 1 of 9"                   # the open entry stays the top one


# ------------------------------------------------------------------ 4. the order
def test_p4_deadline_first_then_blocked_slot_then_first_seen(db):
    n = notes()
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_slot", topic)
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
                     "updated_at) VALUES ('run_slot', 'reel', '2026-12-20T18:00:00', 'pending', '[]', '{}', 'x', 'x')")
    n.post(db, n.NEEDS, "plain", "Oldest plain", "x", subject="Alpha", now=T0)
    n.post(db, n.NEEDS, "slot", "Blocks a post", "x", subject="Beta", run="run_slot", now=T0 + 10)
    n.post(db, n.NEEDS, "due", "Has a deadline", "x", subject="Gamma", now=T0 + 20, due_at=DEADLINE)
    n.post(db, n.NEEDS, "plain2", "Newest plain", "x", subject="Delta", now=T0 + 30)
    text, _ = render(db)
    assert n.plain(text).startswith("Has a deadline · Gamma")
    assert [ln.split(" ", 1)[1] for ln in also_waiting(text)] == [
        "Beta · Blocks a post", "Alpha · Oldest plain", "Delta · Newest plain"]


def test_p4_a_recheck_or_the_same_text_again_never_reorders(db):
    n = notes()
    n.post(db, n.NEEDS, "cond:late:skull", "Rejected, can be made again", "kept", subject="Ancient Skull", now=T0)
    n.post(db, n.NEEDS, "fail:memnon", "Run failed", "x", subject="Colossi of Memnon", now=T0 + 10)
    first, _ = render(db)
    n.checked(db, ["cond:late:skull"], now=T0 + 500)               # "still true · checked"
    n.post(db, n.NEEDS, "cond:late:skull", "Rejected, can be made again", "kept", subject="Ancient Skull",
           now=T0 + 520, replace=True, ring=False)                 # written again, the same text
    text, _ = render(db, T0 + 530)
    assert n.plain(text).startswith("🔔") is False
    assert lines_of(text)[0] == lines_of(first)[0] == "Rejected, can be made again · Ancient Skull"
    assert also_waiting(text) == also_waiting(first) == ["2. Colossi of Memnon"]


def test_p4_a_brand_new_condition_item_never_says_still_true(db):
    n = notes()
    n.post(db, n.NEEDS, "cond:providers", "A provider is unavailable", "Kling: out of credit.", now=T0)
    n.checked(db, ["cond:providers"], now=T0)                       # the scan that raised it checks it too
    text, _ = render(db, T0 + 5)
    assert "still true" not in n.plain(text)
    n.checked(db, ["cond:providers"], now=T0 + 20)                  # the next scan: still true since
    text, _ = render(db, T0 + 25)
    assert "still true · checked" in n.plain(text)


# ------------------------------------------------------------------ 5. act-and-advance, Undo
def test_p5_dismiss_opens_the_next_item_in_place_with_an_undo_line(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.ensure()
    sent = len(fake.sends())
    tap(bot, f"n:{ids['fail:run_memnon']}")                         # open 3, then Dismiss it
    tap(bot, f"n:{ids['fail:run_memnon']}:x")
    assert len(fake.sends()) == sent
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("❌ Run failed · Hal Saflieni Hypogeum")   # the next one, open
    assert "Dismissed Colossi of Memnon · Undo" in n.plain(text)
    undo = next(b for row in rows for b in row if b["text"] == "↩️ Undo")
    assert undo["callback_data"] == f"n:{ids['fail:run_memnon']}:u"         # bound to the item it undoes
    tap(bot, undo["callback_data"])
    assert n.get(db, ids["fail:run_memnon"])["state"] == n.OPEN
    tap(bot, undo["callback_data"])                                          # a second tap changes nothing
    assert n.get(db, ids["fail:run_memnon"])["state"] == n.OPEN


def test_p5_undo_is_gone_after_undo_seconds(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids['fail:run_hal']}:x")
    later = time.time() + n.UNDO_SECONDS + 1
    text, rows = render(db, later)
    assert "Undo" not in n.plain(text) and "↩️ Undo" not in labels(rows)
    monkeypatch.setattr(time, "time", lambda: later)
    assert n.undo_one(db, ids["fail:run_hal"]) == "Too late to undo"
    assert n.get(db, ids["fail:run_hal"])["state"] == n.DISMISSED


def test_p5_an_action_done_advances_and_says_what_was_done(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    item = n.get(db, ids["fail:run_hal"])
    requeue = item["actions"][0]
    monkeypatch.setattr(bot, "_dispatch_in_dashboard", lambda cq, data, handler: bot._item_reply("Back in the queue"))
    monkeypatch.setattr(bot, "_item_action_done", lambda kind, target: True)
    tap(bot, f"n:{item['id']}")
    tap(bot, f"n:{item['id']}:{n.action_ref(requeue)}")
    assert n.get(db, item["id"])["state"] == n.HANDLED
    text, _ = render(db, time.time())
    assert n.plain(text).startswith("🖼 Photo sets not ready")              # the next one, open
    assert "Back in the queue · Hal Saflieni Hypogeum" in n.plain(text)


def test_p5_a_critical_confirm_stays_a_question_and_the_item_stays_open(db, monkeypatch):
    """Post anyway asks first (carspaceask): the tap opens its question in the dashboard; nothing advances."""
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    opened = []
    monkeypatch.setattr(bot, "_dispatch_in_dashboard", lambda cq, data, handler: opened.append(data))
    top = n.get(db, ids["post-failed:7"])
    tap(bot, f"n:{top['id']}:{n.action_ref(top['actions'][0])}")
    assert opened == ["carspaceask:7"]
    assert n.get(db, top["id"])["state"] == n.OPEN
    assert n.plain(render(db, time.time())[0]).startswith("⏳ Carousel without a slot")


def test_p5_a_tap_names_its_item_never_the_one_in_its_place(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids['fail:run_memnon']}:x")
    tap(bot, f"n:{ids['fail:run_memnon']}:x")                       # a replay of the drawn Dismiss
    assert n.get(db, ids["fail:run_hal"])["state"] == n.OPEN           # the item that opened in its place stays


# ------------------------------------------------------------------ 6. Later
def test_p6_later_parks_out_of_the_count_lists_and_restores(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    kling = ids["cond:providers"]
    tap(bot, f"n:{kling}")
    tap(bot, f"n:{kling}:l")                                         # how long?
    _, rows = render(db, time.time())
    assert labels(rows[:2]) == ["For a day", "For a week", "Until it changes", "← Back"]
    tap(bot, f"n:{kling}:lc")
    text, rows = render(db, time.time())
    assert lines_of(text)[1] == "🔔 5 need you · 5 of 5"
    assert "⏸ 1 later" in n.plain(text) and "Parked A provider is unavailable · Undo" in n.plain(text)
    assert "⏸ Later (1)" in labels(rows)
    assert n.pending_pushes(db) == [] or all(i["id"] != kling for i in n.pending_pushes(db))
    tap(bot, "np:l1")
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("⏸ 1 later") and "until it changes" in n.plain(text)
    tap(bot, next(b["callback_data"] for row in rows for b in row if b["text"] == "↩️ 1"))
    text, _ = render(db, time.time())
    assert "later" not in n.plain(text).split("\n")[1] and n.needs_count(db) == 6


def test_p6_a_parked_item_comes_back_on_a_real_change_only(db):
    n = notes()
    item = n.post(db, n.NEEDS, "cond:providers", "A provider is unavailable", "Kling: out of credit.", now=T0)
    assert n.park(db, item["id"], None, now=T0 + 1)
    again = n.post(db, n.NEEDS, "cond:providers", "A provider is unavailable", "Kling: out of credit.",
                   now=T0 + 60, replace=True, ring=True)
    assert not again["push"] and n.is_parked(n.get(db, item["id"]), T0 + 61)   # the same: stays parked, silent
    changed = n.post(db, n.NEEDS, "cond:providers", "2 providers unavailable", "Kling and Runway: out of credit.",
                     now=T0 + 120, replace=True, ring=True)
    assert changed["push"] and not n.is_parked(n.get(db, item["id"]), T0 + 121)


def test_p6_a_dated_later_comes_back_by_itself(db):
    n = notes()
    item = n.post(db, n.NEEDS, "backups", "Backups need attention", "Deferred.", now=T0)
    n.park(db, item["id"], 86400, now=T0)
    assert n.needs_count(db, T0 + 10) == 0
    assert n.needs_count(db, T0 + 86401) == 1
    assert n.plain(render(db, T0 + 86401)[0]).startswith("Backups need attention")


def test_p6_the_migration_adds_the_columns_to_an_existing_table_and_keeps_its_rows(tmp_path):
    """The repository's additive migration (ensure: ALTER TABLE ADD COLUMN when missing): a panel written by the
    stability release keeps its items, and a rollback leaves the new columns unused."""
    from tests.conftest import PipelineDatabase
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": []}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "old.db", topic_bank_file=bank)
    with sqlite3.connect(tmp_path / "old.db") as conn:
        conn.execute("""CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT NOT NULL,
            section TEXT NOT NULL, emoji TEXT NOT NULL DEFAULT '', title TEXT NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '', actions TEXT NOT NULL DEFAULT '[]', run_id TEXT, count INTEGER NOT NULL
            DEFAULT 1, state TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL, updated_at REAL NOT NULL,
            pushed_at REAL, push_pending INTEGER NOT NULL DEFAULT 0, closed_at REAL, alert TEXT, cond_count INTEGER,
            note TEXT, checked_at REAL, members TEXT)""")
        conn.execute("INSERT INTO notifications (dedupe_key, section, title, created_at, updated_at) "
                     "VALUES ('old', 'needs', 'From before', 1, 1)")
    n = notes()
    n._ready.discard(str(db.db_path))
    n.ensure(db)
    with sqlite3.connect(tmp_path / "old.db") as conn:
        have = {r[1] for r in conn.execute("PRAGMA table_info(notifications)")}
    assert {"parked_until", "parked_sig", "due_at", "slot_at"} <= have
    assert [i["title"] for i in n.open_items(db)] == ["From before"]


# ------------------------------------------------------------------ 7. merging by subject
def test_p7_same_subject_is_one_line_and_its_group_page_keeps_each_members_buttons(db, monkeypatch):
    n = notes()
    a = n.post(db, n.NEEDS, "photos-set:claw", "Photo sets not ready", "3 of 9 usable.", emoji="🖼",
               subject="Claw of Archimedes", actions=[{"text": "🖼 Pictures", "callback_data": "cimages:"}], now=T0)
    b = n.post(db, n.NEEDS, "not-ready:claw", "Photos not ready", "Not started.", emoji="🖼",
               subject="Claw of Archimedes", actions=[{"text": "Back to the queue", "callback_data": "requeue:claw"}],
               now=T0 + 1)
    n.post(db, n.NEEDS, "fail:x", "Run failed", "x", emoji="❌", subject="Petra", now=T0 - 5)
    text, rows = render(db)
    assert also_waiting(text) == ["2. 🖼 Claw of Archimedes (2)"]
    assert lines_of(text)[1] == "🔔 2 need you · 1 of 2"
    group = next(b_ for row in rows for b_ in row if b_["text"] == "2")["callback_data"]
    assert group.startswith("np:g")
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, group)
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🖼 Claw of Archimedes · 2 items")
    own = cbs(rows)
    assert f"n:{a['id']}:{n.action_ref(n.get(db, a['id'])['actions'][0])}" in own and f"n:{a['id']}:x" in own
    assert f"n:{b['id']}:{n.action_ref(n.get(db, b['id'])['actions'][0])}" in own and f"n:{b['id']}:x" in own
    assert "① Pictures" not in labels(rows) and "① 🖼 Pictures" in labels(rows)
    assert f"n:{a['id']}:o" in own and f"n:{b['id']}:o" in own       # each member's whole text, by itself
    tap(bot, f"n:{b['id']}:o")
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🖼 Photos not ready · Claw of Archimedes\n🔔 2 need you · 2 of 2")
    assert "Not started." in n.plain(text) and "3 of 9 usable." not in n.plain(text)
    assert [{"text": "← Group", "callback_data": group}] in rows
    tap(bot, group)
    assert n.plain(render(db, time.time())[0]).startswith("🖼 Claw of Archimedes · 2 items")
    tap(bot, f"n:{a['id']}:x")                                       # one member left: it opens as itself
    assert n.plain(render(db, time.time())[0]).startswith("🖼 Photos not ready · Claw of Archimedes")


def test_p7_never_merged_by_text(db):
    n = notes()
    n.post(db, n.NEEDS, "fail:a", "Run failed", "The same words.", subject="Colossi of Memnon", now=T0)
    n.post(db, n.NEEDS, "fail:b", "Run failed", "The same words.", subject="Hal Saflieni", now=T0 + 1)
    n.post(db, n.NEEDS, "cond:reviews", "Reviews waiting", "x", subject="3", now=T0 + 2)
    n.post(db, n.NEEDS, "cond:timed-out", "3 reviews timed out", "x", subject="3", now=T0 + 3)
    text, _ = render(db)
    assert lines_of(text)[1] == "🔔 4 need you · 1 of 4"


# ------------------------------------------------------------------ 8. info folded
def test_p8_info_folds_to_one_line_and_dismiss_all_moves_to_the_info_page(db, monkeypatch):
    n = notes()
    post_all(db)
    text, rows = render(db)
    assert "ℹ️ 10 info" in n.plain(text) and "Dismiss all info" not in labels(rows)
    assert "ℹ️ Info (10)" in labels(rows)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:i1")
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("ℹ️ 10 info")
    assert all(n.tg_len(ln) <= 32 for ln in lines_of(text)[2:12])
    dismiss = next(b for row in rows for b in row if b["text"] == "Dismiss all info")
    tap(bot, dismiss["callback_data"])
    assert n.panel_items(db, time.time())["info"] == []
    text, rows = render(db, time.time())
    assert "Dismissed 10 info · Undo" in n.plain(text) and "↩️ Undo info" in labels(rows)


# ------------------------------------------------------------------ 9. the pin strip
def test_p9_the_pin_strip_leads_with_the_open_items_title(db, monkeypatch):
    n = notes()
    n.set_checks(db, True)
    post_all(db)
    bot, fake = make_bot(db, monkeypatch)
    mid = bot.layout.ensure()
    assert fake.pinned and fake.pinned[-1] == mid
    sent = fake.messages[mid]["text"]
    strip = " ".join(n.plain(sent).split())
    assert strip.startswith("⏳ Carousel without a slot · Lycurgus Cup")
    assert strip[:40].startswith("⏳ Carousel without a slot")


# ------------------------------------------------------------------ 10. proposal receipts
@pytest.fixture
def proposal(db, tmp_path, monkeypatch):
    from src import improve
    monkeypatch.setattr(improve, "PATCHES_FILE", tmp_path / "prompt_patches.json")
    monkeypatch.setattr(improve, "QUEUE_FILE", tmp_path / "queue.md")
    monkeypatch.setattr(improve, "_append_queue", lambda entry: "docs/improvements/queue.md")
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    topic = db.list_all_topics()[0]["id"]
    for i in range(3):
        db.create_run(f"run_{i}", topic)
        improve.record(db, "release.asset_rights", f"clip {i}", "release", run_id=f"run_{i}")
    made = improve.make_proposals(db)
    return next(p for p in made if p["status"] == "ready")


def _handler(db, bot):
    from src.control import make_command_handler
    return make_command_handler(db, lambda: None, lambda *a, **k: "", send_message=lambda text, buttons=None:
                                bot.notify(text, buttons=buttons, record_alert=False, group="studio"))


_TAPS = itertools.count(1)


def _callback(bot, data, mid, handler):
    k = next(_TAPS)
    bot._process_update({"update_id": 7000 + k, "callback_query": {
        "id": f"pq{k}", "data": data, "from": {"id": 7}, "message": {"message_id": mid, "chat": {"id": 100}}}},
        handler)


@pytest.mark.parametrize("decision", ["impok", "impno"])
def test_p10_a_proposal_opens_in_place_and_its_decision_toasts_back_to_the_list(db, monkeypatch, proposal, decision):
    bot, fake = make_bot(db, monkeypatch)
    handler = _handler(db, bot)
    dash = bot.show_dashboard()
    before = set(fake.messages)
    _callback(bot, "cimprove:", dash, handler)
    _callback(bot, f"impinfo:{proposal['id']}", dash, handler)
    assert set(fake.messages) == before                              # the card is drawn in the dashboard
    assert "Improvement proposal" in fake.messages[dash]["text"]
    _callback(bot, f"{decision}:{proposal['id']}", dash, handler)
    assert set(fake.messages) == before                              # no receipt message
    assert fake.messages[dash]["text"].startswith("🧭 <b>Improvements</b>")   # back on the list
    toasts = [d.get("text", "") for m, d in fake.calls if m == "answerCallbackQuery"]
    assert re.match(r"(Queued|Declined)", toasts[-1])


def test_p10_a_decision_on_an_old_card_message_leaves_no_receipt(db, monkeypatch, proposal):
    """A card sent as its own message before this release: the decision deletes it and draws the list in the
    dashboard."""
    bot, fake = make_bot(db, monkeypatch)
    handler = _handler(db, bot)
    dash = bot.show_dashboard()
    fake.messages[555] = {"text": "🧭 Improvement proposal"}
    _callback(bot, f"impno:{proposal['id']}", 555, handler)
    assert 555 in fake.deleted
    assert fake.messages[dash]["text"].startswith("🧭 <b>Improvements</b>")


def test_p10_typed_improve_draws_in_the_dashboard(db, monkeypatch, proposal):
    bot, fake = make_bot(db, monkeypatch)
    handler = _handler(db, bot)
    dash = bot.show_dashboard()
    before = set(fake.messages)
    fake.messages[900] = {"text": "/improve"}
    bot._process_update({"update_id": 901, "message": {"message_id": 900, "chat": {"id": 100}, "from": {"id": 7},
                                                       "date": int(time.time()), "text": "/improve"}}, handler)
    assert set(fake.messages) - before - {900} == set()
    assert fake.messages[dash]["text"].startswith("🧭 <b>Improvements</b>")


def test_p10_the_proposal_screen_is_registered(db):
    from src.telegram_ui import SCREENS
    assert SCREENS["impinfo"][2] == "cimprove:"
