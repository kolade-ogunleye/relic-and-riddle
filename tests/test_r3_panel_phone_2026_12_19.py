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
    assert "Also waiting" in plain and any(b["text"] == "🕘 Can wait (10)" for b in rows[-1])   # folded into one button
    for _, _, _, _, body in INFO:
        assert body not in plain
    assert all(len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64 for row in rows for b in row)


# ------------------------------------------------------------------ 1. the header
def test_p1_header_counts_need_you_items_as_the_push_alert_does_and_no_position(db, monkeypatch):
    """M4: "🔔 N need you", N the Needs-you ITEMS (needs_count, the push alert's count), never "· k of N" (QF-153,
    operator 2026-12-03). The open entry is the one Also waiting does not list."""
    n = notes()
    ids = post_all(db)
    text, _ = render(db)
    assert lines_of(text)[1] == "🔔 6 need you" and n.needs_count(db, NOW) == 6
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids['fail:run_hal']}")   # number 3
    text, _ = render(db, time.time())
    assert lines_of(text)[1] == "🔔 6 need you" and " of " not in lines_of(text)[1]
    assert "Hal Saflieni" not in " ".join(also_waiting(text))   # the open entry is not listed
    n.post(db, n.NEEDS, "fail:hal2", "Test run failed", "x", subject="Hal Saflieni Hypogeum", now=T0 + 900)
    text, _ = render(db, time.time())
    assert lines_of(text)[1] == "🔔 7 need you" and n.needs_count(db, NOW) == 7   # a group counts its items


# ------------------------------------------------------------------ 2. the top item open, with its real buttons
def test_p2_top_item_opens_in_full_with_its_real_buttons_only(db):
    n = notes()
    post_all(db)
    top = n.open_item(db, "post-failed:7")
    text, rows = render(db)
    assert n.plain(text).startswith(f"🖼 Lycurgus Cup · no slot · {n.due_text(DEADLINE, NOW)}\n")   # R2: deadline
    assert "The Roman Cup That Shifts from Green to Red" in n.plain(text)   # its body, open
    own = [f"n:{top['id']}:{n.action_ref(a)}" for a in top["actions"]]
    assert cbs(rows[:2])[:2] == own
    assert labels(rows[:1]) == ["▶️ Post anyway", "Let it expire", "Dismiss"]   # no invented verb; no Later (H2)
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
    assert [ln.split(".")[0] for ln in lines] == ["1", "2", "3", "4", "5"]
    assert all(n.tg_len(ln) <= 32 for ln in lines)
    assert "4. ❌ Colossi of Memnon · failed" in lines                       # its kind word, when it fits (L4)
    numbers = next(row for row in rows if [b["text"] for b in row] == ["1", "2", "3", "4", "5"])
    assert numbers[2]["callback_data"] == f"n:{ids['fail:run_hal']}"
    assert not any(b["text"] in ("◀", "▶") for row in rows for b in row)   # 6 entries: no arrows
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.ensure()
    sent = len(fake.sends())
    tap(bot, numbers[2]["callback_data"])
    assert len(fake.sends()) == sent                                       # the same message, edited
    text, _ = render(db, time.time())
    assert n.plain(text).startswith("❌ Run failed · Hal Saflieni Hypogeum")
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["1", "2", "3", "4", "5"]


def test_p3_arrows_only_past_seven_entries(db, monkeypatch):
    n = notes()
    for k in range(7):
        n.post(db, n.NEEDS, f"k{k}", f"Thing {k}", "x", subject=f"Topic {k}", now=T0 + k)
    _, rows = render(db)
    assert not any(b["text"] in ("◀", "▶") for row in rows for b in row)
    for k in range(7, 9):
        n.post(db, n.NEEDS, f"k{k}", f"Thing {k}", "x", subject=f"Topic {k}", now=T0 + k)
    text, rows = render(db)
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["1", "2", "3", "4", "5", "6"]
    pager = next(row for row in rows if any(b["text"] == "▶" for b in row))
    assert [b["text"] for b in pager] == ["▶"] and pager[0]["callback_data"] == "np:2"
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:2")
    text, rows = render(db, time.time())
    assert [ln.split(".")[0] for ln in also_waiting(text)] == ["7", "8"]
    assert lines_of(text)[0].startswith("Thing 8")                         # the open entry stays the top one


# ------------------------------------------------------------------ 4. the order
def test_p4_deadline_first_then_blocked_slot_then_newest_first(db):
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
    assert [ln.split(" ", 1)[1] for ln in also_waiting(text)] == [       # design point 2: newest first in each
        "Beta · blocks a post", "Delta · newest plain", "Alpha · oldest plain"]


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
    assert lines_of(text)[0] == lines_of(first)[0] == "Run failed · Colossi of Memnon"
    assert also_waiting(text) == also_waiting(first) == ["1. Ancient Skull · rejected"]


def test_p4_a_condition_says_no_time_while_it_holds_and_when_its_check_stopped(db):
    n = notes()
    n.post(db, n.NEEDS, "cond:providers", "A provider is unavailable", "Kling: out of credit.", now=T0)
    n.checked(db, ["cond:providers"], now=T0 + 20)
    assert "tg-time" not in render(db, T0 + 25)[0]                  # rc93: it holds, or it would not stand here
    assert "not checked since" in n.plain(render(db, T0 + 20 + n.CHECK_FRESH_SECONDS)[0])


# ------------------------------------------------------------------ 5. act-and-advance, Undo
def test_p5_dismiss_opens_the_next_item_in_place_with_an_undo_line(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.ensure()
    sent = len(fake.sends())
    tap(bot, f"n:{ids['fail:run_memnon']}")                         # open 5, then Dismiss it
    tap(bot, f"n:{ids['fail:run_memnon']}:x")
    assert len(fake.sends()) == sent
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🔁 Rejected, can be made again · Ancient Skull")   # the next one, open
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
    assert n.plain(text).startswith("❌ Run failed · Colossi of Memnon")    # the next one, open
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
    # drawn at the data's own clock: at the real one the fixed DEADLINE (24 Dec) passes and "closes" becomes "closed"
    assert n.plain(render(db)[0]).startswith(f"🖼 Lycurgus Cup · no slot · {n.due_text(DEADLINE, NOW)}")


def test_p5_a_tap_names_its_item_never_the_one_in_its_place(db, monkeypatch):
    n = notes()
    ids = post_all(db)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids['fail:run_memnon']}:x")
    tap(bot, f"n:{ids['fail:run_memnon']}:x")                       # a replay of the drawn Dismiss
    assert n.get(db, ids["cond:late:run_skull"])["state"] == n.OPEN    # the item that opened in its place stays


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
    assert lines_of(text)[1] == "🔔 5 need you"
    assert "Parked A provider is unavailable · Undo" in n.plain(text)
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
    item = n.post(db, n.NEEDS, "preflight", "Backups need attention", "Deferred.", now=T0)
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
def test_p7_same_subject_is_one_entry_its_most_urgent_member_open_and_a_page_for_all(db, monkeypatch):
    """Grill 6, M1, M2: items about one subject are one entry. Its most urgent member speaks for it: open with its
    own buttons when the entry is on top ("(+1)" in the pin strip), or as its line under Also waiting. 📂 All 2 (or
    the line's number) opens the group's page: a line per member and, as it fits one screen, each member's own
    buttons led by its number (round 3); a member opened by itself (Open, where the page is too long) has ← Group."""
    n = notes()
    a = n.post(db, n.NEEDS, "photos-set:claw", "Photo sets not ready", "3 of 9 usable.", emoji="🖼",
               subject="Claw of Archimedes", actions=[{"text": "🖼 Pictures", "callback_data": "cimages:"}], now=T0)
    b = n.post(db, n.NEEDS, "photos-none:claw", "Photos not ready", "Not started.", emoji="🖼",
               subject="Claw of Archimedes", actions=[{"text": "Back to the queue", "callback_data": "requeue:claw"}],
               now=T0 + 1)
    n.post(db, n.NEEDS, "fail:x", "Run failed", "x", emoji="❌", subject="Petra", now=T0 - 5)
    text, rows = render(db)
    assert lines_of(text)[:2] == ["🖼 Photos not ready · Claw of Archimedes (+1)", "🔔 3 need you"]
    assert also_waiting(text) == ["1. ❌ Petra · failed"]
    own = cbs(rows)
    assert f"n:{b['id']}:{n.action_ref(n.get(db, b['id'])['actions'][0])}" in own and f"n:{b['id']}:x" in own
    group = next(x for row in rows for x in row if x["text"] == "📂 All 2")["callback_data"]
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, group)
    text, rows = render(db, time.time())
    assert lines_of(text)[0] == "📂 Claw of Archimedes · 2 items"
    assert lines_of(text)[3:] == ["① 🖼 Photos not ready", "② 🖼 Photo sets not ready"]
    ref_a, ref_b = (n.action_ref(n.get(db, i["id"])["actions"][0]) for i in (a, b))
    assert cbs(rows) == [f"n:{b['id']}:{ref_b}", f"n:{b['id']}:x", f"n:{b['id']}:l",
                         f"n:{a['id']}:{ref_a}", f"n:{a['id']}:x", f"n:{a['id']}:l",
                         f"n:{b['id']}:o", f"n:{a['id']}:o", "np:1"]      # M2: ① ② open each member alone
    assert labels(rows)[:3] == ["① Back to the queue", "① Dismiss", "① Later"]
    assert labels(rows)[-3:] == ["①", "②", "← Back"]
    tap(bot, f"n:{a['id']}:o")                                       # ②: the member alone, its own text
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🖼 Photo sets not ready · Claw of Archimedes\n🔔 3 need you")   # alone: no (+1)
    assert "3 of 9 usable." in n.plain(text) and "Not started." not in n.plain(text)
    assert [{"text": "← Group", "callback_data": group}] in rows
    assert also_waiting(text) == ["1. ❌ Petra · failed"]                  # the open entry is the one not listed
    tap(bot, f"n:{a['id']}:x")                                       # one member left: it opens as itself
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🖼 Photos not ready · Claw of Archimedes\n")
    assert not any(x["text"].startswith("📂") for row in rows for x in row)
    n.post(db, n.NEEDS, "fail:y", "Run failed", "y", emoji="❌", subject="Petra", now=T0 + 5)   # Petra, newest
    n.post(db, n.NEEDS, "photos-set:claw", "Photo sets not ready", "4 of 9 usable.", emoji="🖼",
           subject="Claw of Archimedes", now=T0 + 2)   # rc93: news; the same words stay dismissed
    n.set_view(db)                                                   # the default view (as after RETURN_SECONDS)
    text, _ = render(db, time.time())
    assert also_waiting(text) == ["1. 🖼 Claw of Archimedes (2)"]   # a group's line: its count, never "2 items"


def test_l7_a_stale_group_button_says_the_list_changed_and_opens_nothing_else(db, monkeypatch):
    n = notes()
    n.post(db, n.NEEDS, "a", "Run failed", "x", subject="Petra", now=T0)
    n.post(db, n.NEEDS, "b", "Photos not ready", "y", subject="Petra", now=T0 + 1)
    stale = f"np:g{n.group_ref(n.group_key({'subject': 'Petra'}))}"
    n.close_key(db, "a", n.HANDLED)
    bot, fake = make_bot(db, monkeypatch)
    tap(bot, stale)
    toasts = [d.get("text", "") for m, d in fake.calls if m == "answerCallbackQuery"]
    assert toasts[-1] == "That list changed."
    assert n.is_home(n.view(db))


def test_p7_never_merged_by_text(db):
    n = notes()
    n.post(db, n.NEEDS, "fail:a", "Run failed", "The same words.", subject="Colossi of Memnon", now=T0)
    n.post(db, n.NEEDS, "fail:b", "Run failed", "The same words.", subject="Hal Saflieni", now=T0 + 1)
    n.post(db, n.NEEDS, "cond:reviews", "Reviews waiting", "x", subject="3", now=T0 + 2)
    n.post(db, n.NEEDS, "cond:timed-out", "3 reviews timed out", "x", subject="3", now=T0 + 3)
    text, _ = render(db)
    assert lines_of(text)[1] == "🔔 4 need you" and len(also_waiting(text)) == 3   # four entries, none merged


# ------------------------------------------------------------------ 8. info folded
def test_p8_info_folds_to_one_line_and_dismiss_all_moves_to_the_info_page(db, monkeypatch):
    n = notes()
    post_all(db)
    text, rows = render(db)
    assert "Clear them all" not in labels(rows)
    assert "🕘 Can wait (10)" in labels(rows)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:i1")
    text, rows = render(db, time.time())
    assert n.plain(text).startswith("🕘 Can wait · 10")
    assert all(n.tg_len(ln) <= 32 for ln in lines_of(text)[2:12])
    dismiss = next(b for row in rows for b in row if b["text"] == "Clear them all")
    tap(bot, dismiss["callback_data"])
    assert n.panel_items(db, time.time())["info"] == []
    text, rows = render(db, time.time())
    assert "10 cleared · Undo" in n.plain(text) and "↩️ Undo" in labels(rows)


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
    # a timed item's pin is the compact form, its deadline whole (R2): what, its kind and when it closes. The pin is
    # drawn at the real clock and names the day of a deadline that is not today (rc86 A8), so the same rule is read
    # here (fix round 2, F5: without `day` this failed within a day of DEADLINE, before and after it)
    assert strip.startswith(f"🖼 Lycurgus Cup · no slot · {n.due_text(DEADLINE, time.time(), day=True)} ")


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


# ====================================================================== fix round 1 (review 2026-12-19)
HOUR = 3600.0


def _review_condition(due, subject="Underground City of Derinkuyu"):
    return {"key": "cond:reviews", "section": "needs", "emoji": "🎬", "title": "Review waiting", "subject": subject,
            "body": "Closes at Sat 07:09.", "count": 1,
            "actions": [{"text": "🎬 Reviews", "callback_data": "creviews:"}],
            "due": due}


def test_h1_on_the_dev_scenario_the_review_that_closes_opens_not_the_old_gate_item(db, monkeypatch):
    """The reviewer's dev panel (18 Dec 20:15): a gate item from 21 days before, failures and timeouts, and the
    review of Derinkuyu that closes in about 11 h, its row written before deadlines were kept (due_at NULL). The next
    condition scan gives the row its deadline without writing it again, and the review opens on top, its group's
    timeouts beside it; the gate item is listed under it, newest first among the rest."""
    from src import notice_conditions
    n = notes()
    now = T0 + 3 * HOUR
    n.post(db, n.NEEDS, "gate:run_roman", "Blocked at the release gate", "not approved", emoji="⛔",
           subject="Roman Self-Healing Concrete", now=now - 21 * 86400)
    derinkuyu = "Underground City of Derinkuyu"
    for k, (key, title, subject) in enumerate([("fail:run_nazca", "Review timed out", "Nazca Lines"),
                                                ("fail:run_dod", "Run failed", "Roman Dodecahedra"),
                                                ("fail:run_der1", "Review timed out", derinkuyu),
                                                ("fail:run_der2", "Review timed out", derinkuyu)]):
        n.post(db, n.NEEDS, key, title, "Nothing was posted.", emoji="⏰" if "timed" in title else "❌",
               subject=subject, now=now - (10 - k) * 86400)
    review = _review_condition(None)
    n.post(db, n.NEEDS, "cond:reviews", review["title"], review["body"], emoji="🎬", subject=review["subject"],
           actions=review["actions"], now=now - 12 * 86400)                   # as the stability release wrote it
    before = n.get(db, n.open_item(db, "cond:reviews")["id"])
    assert before["due_at"] is None
    assert not n.plain(render(db, now)[0]).startswith("🎬 Review waiting")    # with no deadline it is not on top
    closes = now + 11 * HOUR
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [_review_condition(closes)])
    rev = n.revision(db)
    notice_conditions.sync(db, now)
    after = n.get(db, before["id"])
    assert after["due_at"] == closes and after["updated_at"] == before["updated_at"]   # backfilled, not rewritten
    assert after["created_at"] == before["created_at"] and n.revision(db) > rev
    text, rows = render(db, now)
    head = lines_of(text)[0]
    assert n.panel_items(db, now)["needs"][0]["id"] == before["id"]           # the review is the open item
    # subject cut, deadline kept; it closes tomorrow, so the head names the day (rc86 A8: it said "closes 07:09"),
    # and the count is shortened before the subject loses its second word (fix round 1, the lander's ruling)
    assert head == f"🎬 Underground City · review · {n.due_text(closes, now, day=True)} +2"
    assert "Closes at Sat 07:09." in n.plain(text)
    assert "Later" not in labels(rows)                                        # a review closes: never parked (H2)
    lines = also_waiting(text)
    assert lines[0].startswith("1. ❌ Roman Dodecahedra") and lines[-1].startswith("3. ⛔ Roman Self-Healing")


def test_h1_newest_first_within_a_class_and_a_recheck_never_restamps_created_at(db):
    n = notes()
    old = n.post(db, n.NEEDS, "cond:old", "Old condition", "x", now=T0)
    n.post(db, n.NEEDS, "new", "New failure", "y", subject="Petra", now=T0 + 60)
    assert lines_of(render(db, T0 + 61)[0])[0].startswith("New failure")
    n.checked(db, ["cond:old"], now=T0 + 120)
    n.post(db, n.NEEDS, "cond:old", "Old condition", "x", now=T0 + 130, replace=True, ring=False)
    assert n.get(db, old["id"])["created_at"] == T0
    assert lines_of(render(db, T0 + 131)[0])[0].startswith("New failure")


def test_l2_a_deadline_the_condition_no_longer_has_is_cleared(db, monkeypatch):
    from src import notice_conditions
    n = notes()
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [_review_condition(T0 + HOUR)])
    notice_conditions.sync(db, T0)
    assert n.open_item(db, "cond:reviews")["due_at"] == T0 + HOUR
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [_review_condition(None)])
    notice_conditions.sync(db, T0 + 60)
    assert n.open_item(db, "cond:reviews")["due_at"] is None


# ------------------------------------------------------------------ H2: Later never hides a timed item
def test_h2_later_is_not_offered_on_a_deadline_a_booked_slot_or_the_reviews(db, monkeypatch):
    n = notes()
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_slot", topic)
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
                     "updated_at) VALUES ('run_slot', 'reel', '2026-12-20T18:00:00', 'pending', '[]', '{}', 'x', 'x')")
    due = n.post(db, n.NEEDS, "post-failed:7", "Carousel without a slot", "x", subject="Lycurgus Cup", now=T0,
                 due_at=DEADLINE, actions=[{"text": "⏹ Let it expire", "callback_data": "carexpire:7"}])
    slot = n.post(db, n.NEEDS, "fail:run_slot", "Run failed", "x", subject="Beta", run="run_slot", now=T0 + 1)
    rev = n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "x", subject="Gamma", now=T0 + 2, due_at=DEADLINE)
    free = n.post(db, n.NEEDS, "preflight", "Backups need attention", "Deferred.", now=T0 + 3)
    bot, fake = make_bot(db, monkeypatch)
    booked = n.upcoming_slots(db)["run_slot"]
    for item, why in ((due, "It has a deadline"),
                      (slot, "Its run is booked for "   # R5, a sentence: with its zone (rc84 item 1)
                             f"{n.due_text(booked, time.time(), short=True, zone=True)}"),
                      (rev, "It has a deadline")):
        tap(bot, f"n:{item['id']}")
        _, rows = render(db, time.time())
        assert "Later" not in labels(rows), item
        tap(bot, f"n:{item['id']}:lc")                                   # an old keyboard's Later: refused
        assert not n.get(db, item["id"])["parked_until"]
        assert [d.get("text") for m, d in fake.calls if m == "answerCallbackQuery"][-1] == (
            f"{why}: it stays in Needs you.")
    tap(bot, f"n:{free['id']}")
    assert "Later" in labels(render(db, time.time())[1])


@pytest.mark.parametrize("before", [HOUR, 60.0, -60.0], ids=["deadline-1h", "deadline-1min", "deadline+1min"])
def test_h2_a_parked_item_that_gains_a_deadline_is_back_at_once_and_counts(db, before):
    n = notes()
    item = n.post(db, n.NEEDS, "post-failed:7", "Carousel without a slot", "No slot yet.", subject="Lycurgus Cup",
                  now=T0)
    assert n.park(db, item["id"], None, now=T0 + 1) and n.needs_count(db, T0 + 2) == 0
    n.post(db, n.NEEDS, "post-failed:7", "Carousel without a slot", "No slot yet.", subject="Lycurgus Cup",
           now=T0 + 10, due_at=DEADLINE, replace=True)                    # the same words, now with its deadline
    at = DEADLINE - before
    row = n.get(db, item["id"])
    assert not n.is_parked(row, at) and n.needs_count(db, at) == 1
    assert lines_of(render(db, at)[0])[0].startswith("Lycurgus Cup · no slot · close")   # closes / closed
    assert n.panel_items(db, at)["later"] == []


def test_h2_a_parked_item_whose_run_gets_a_booked_slot_counts_again(db):
    n = notes()
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_b", topic)
    item = n.post(db, n.NEEDS, "fail:run_b", "Run failed", "x", subject="Beta", run="run_b", now=T0)
    n.park(db, item["id"], 7 * 86400, now=T0)
    assert n.needs_count(db, T0 + 5) == 0
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
                     "updated_at) VALUES ('run_b', 'reel', '2026-12-20T18:00:00', 'pending', '[]', '{}', 'x', 'x')")
    assert n.needs_count(db, T0 + 6) == 1 and n.panel_items(db, T0 + 6)["needs"][0]["id"] == item["id"]


def test_l3_a_repeat_while_parked_is_one_item_counted_once(db):
    n = notes()
    item = n.post(db, n.NEEDS, "fail:z", "Run failed", "The provider refused.", subject="Petra", now=T0)
    n.park(db, item["id"], None, now=T0 + 1)
    n.post(db, n.NEEDS, "fail:z", "Run failed", "The provider refused.", subject="Petra", now=T0 + 60)
    row = n.get(db, item["id"])
    assert row["count"] == 1 and n.is_parked(row, T0 + 61)
    assert "counted once" in n.plain(n._later_page(n.panel_items(db, T0 + 61), T0 + 61)[0])


# ------------------------------------------------------------------ M1: a group speaks with its most urgent member
def test_m1_a_groups_line_and_pin_carry_its_most_urgent_members_kind_and_deadline(db, monkeypatch):
    n = notes()
    now = T0
    n.post(db, n.NEEDS, "fail:der1", "Review timed out", "x", emoji="⏰", subject="Derinkuyu", now=now - 9 * 86400)
    n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "Closes at 07:09.", emoji="🎬", subject="Derinkuyu",
           now=now - HOUR, due_at=now + 11 * HOUR)
    n.post(db, n.NEEDS, "fail:der2", "Review timed out", "y", emoji="⏰", subject="Derinkuyu", now=now - 8 * 86400)
    n.post(db, n.NEEDS, "gate:old", "Blocked at the release gate", "z", emoji="⛔", subject="Rome",
           now=now - 21 * 86400)
    text, _ = render(db, now)
    closes = n.due_text(now + 11 * HOUR, now)
    # the head names tomorrow's day beside the whole subject (rc86 A8; no zone's label: fix round 1); the list line
    # below is as it was. T0 is a naive local time, so whether now + 11 h is another day depends on the machine's
    # zone (UTC on CI): a deadline later today keeps the whole head (event, subject, deadline), as before A8
    if n.other_day(now + 11 * HOUR, now):
        head = f"🎬 Derinkuyu · review · {n.due_text(now + 11 * HOUR, now, day=True)} (+2)"
    else:
        head = f"🎬 Review waiting · Derinkuyu · {closes} (+2)"
    assert lines_of(text)[0] == head
    n.post(db, n.NEEDS, "post-failed:9", "Carousel without a slot", "w", emoji="🖼", subject="Petra", now=now,
           due_at=now + 2 * HOUR)                                               # a sooner deadline goes on top
    text, _ = render(db, now)
    line = also_waiting(text)[0]
    assert line == f"1. 🎬 Derinkuyu · {closes}"   # the review's own mark, never a timeout's ⏰ (R1)
    assert n.tg_len(line) <= n.LIST_LINE
    assert also_waiting(text)[1] == "2. ⛔ Rome · blocked"


def test_m1_a_deadline_is_never_dropped_from_a_line_the_subject_is_cut_first(db):
    n = notes()
    n.post(db, n.NEEDS, "a", "Run failed", "x", subject="Top", now=T0 + 5)
    n.post(db, n.NEEDS, "b", "Carousel without a slot", "x", emoji="🖼",
           subject="The Roman Cup That Shifts from Green to Red", now=T0, due_at=T0 + 3 * HOUR)
    n.post(db, n.NEEDS, "c", "Run failed", "x", subject="Top", now=T0 + 6, due_at=T0 + HOUR)
    line = also_waiting(render(db, T0)[0])[0]
    # R1: "closes <time>" kept whole with its verb; the kind and the subject's tail words go first
    # rc99: the words kept say which topic it is ("The Roman" names two of them)
    assert line == f"1. 🖼 Roman Cup · {n.due_text(T0 + 3 * HOUR, T0)}"
    assert n.tg_len(line) <= n.LIST_LINE


# ------------------------------------------------------------------ M2: a group's page fits a phone
def _members(db, count, subject="Toxic Rivers of China's", now=T0):
    n = notes()
    out = []
    for k in range(count):
        out.append(n.post(db, n.NEEDS, f"fail:run_tox{k}", ["Run failed", "Review timed out", "Test run failed",
                                                            "Rejected, can be made again"][k % 4],
                          "Nothing was posted. " * 3, emoji="❌", subject=subject,
                          actions=[{"text": "Re-render", "callback_data": f"rerender:{k}"},
                                   {"text": "Details", "callback_data": f"chist:{k}"}], now=now + k)["id"])
    return out


@pytest.mark.parametrize("count", [5, 12])
def test_m2_a_group_page_fits_one_phone_screen_and_every_member_has_its_open(db, monkeypatch, count):
    n = notes()
    ids = _members(db, count)
    n.post(db, n.NEEDS, "other", "Run failed", "x", subject="Petra", now=T0 + 99)
    post_all(db, needs=[])                                                     # ten info, folded
    bot, _ = make_bot(db, monkeypatch)
    text, rows = render(db, time.time())
    group = next(x for row in rows for x in row if x["text"] == "1")["callback_data"]
    tap(bot, group)
    seen, pages = [], -(-count // n.GROUP_ROOM)
    for page in range(1, pages + 1):
        if page > 1:
            tap(bot, f"{group}{page}")
        text, rows = render(db, time.time())
        assert phone_height(text, rows) <= 30, (page, phone_height(text, rows), text)
        assert all(len(row) <= 4 for row in rows)
        assert all(n.tg_len(ln) <= n.LIST_LINE for ln in lines_of(text)[3:])
        seen += [int(cb.split(":")[1]) for cb in cbs(rows) if cb.endswith(":o")]
    assert sorted(seen) == sorted(ids)                                         # nobody is dropped (was [:10])


# ------------------------------------------------------------------ M3: a body with its own quote keeps to 6 lines
def test_m3_a_body_with_its_own_quote_opens_on_six_phone_lines(db):
    n = notes()
    body = ("not approved (auto-approve flag)\n<b>\"Rome's Concrete Mystery: Why Roman Structures Endure 🏛️\" "
            "(Pantheon) · 28 Nov 03:21</b>\n<blockquote expandable>visual_checks: captions: 3.49:1 at 39.54s on the "
            "master (needs 4.5:1)\nvisual_checks: beat 2, 0:04-0:09 (minor): " + "the caption and the narration "
            "differ " * 12 + "</blockquote>\nNothing was posted. Its Details say whether and how it can be made "
                             "again.")
    n.post(db, n.NEEDS, "gate:r", "Blocked at the release gate", body, emoji="⛔", subject="Roman Self-Healing",
           actions=[{"text": "Details", "callback_data": "chist:r"}], now=T0)
    text, rows = render(db)
    block = text.split("\n\n")[1]
    meta = block.rsplit("\n", 1)[0]                                            # its time is the line after
    assert n.folded_height(meta) <= n.OPEN_LINES
    assert block.count("<blockquote") == 1 and "<blockquote><blockquote" not in block
    assert "Nothing was posted" in n.plain(block)                              # nothing lost: folded, not cut
    assert phone_height(text, rows) <= 30


# ------------------------------------------------------------------ M5: render tests at 1, 2, 7 and 20 items
@pytest.mark.parametrize("count", [1, 2, 7, 20])
def test_m5_the_default_view_fits_one_phone_screen_at_1_2_7_and_20_items(db, count):
    n = notes()
    n.set_checks(db, True)
    needs = [(f"fail:run_{k}", "❌", "Run failed", f"Topic number {k} of the week",
              "Nothing was posted. The voice provider refused the request (HTTP 429) after three tries.",
              [{"text": "Re-render", "callback_data": f"rerender:{k}"},
               {"text": "Details", "callback_data": f"chist:{k}"}],
              {}) for k in range(count)]
    post_all(db, needs=needs)
    text, rows = render(db)
    assert phone_height(text, rows) <= 30, (count, phone_height(text, rows), text)
    assert lines_of(text)[1] == f"🔔 {count} {'needs' if count == 1 else 'need'} you"
    assert all(n.tg_len(ln) <= n.LIST_LINE for ln in also_waiting(text))
    assert len(also_waiting(text)) == min(count - 1, n.LIST_ROOM)


# ------------------------------------------------------------------ L1, L6
def test_l1_a_not_drafted_facebook_slot_notice_is_ordered_by_its_slot(db, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from src import fb_text_post
    n = notes()
    slot = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)

    def broken(*a):
        raise RuntimeError("the writer is down")
    hooks = SimpleNamespace(enabled=lambda db: True, slots_between=lambda a, b, db: [slot],
                            make_draft=broken)
    monkeypatch.setattr(fb_text_post, "_hooks", lambda lane: hooks)
    monkeypatch.setattr(fb_text_post, "_for_slot", lambda *a: None)
    monkeypatch.setattr(fb_text_post, "feed_day_taken", lambda *a, **k: None)
    monkeypatch.setattr(fb_text_post, "source_run", lambda *a: "run_x")
    bot, _ = make_bot(db, monkeypatch)
    fb_text_post.plan_drafts(db, now=datetime(2026, 12, 19, 12, 0, tzinfo=UTC), say=bot.notify)
    item = next(i for i in n.open_items(db) if i["dedupe_key"].endswith("-slot:2026-12-21"))
    assert item["slot_at"] == slot.timestamp() and n.rank(item, {})[0] == 1


def test_l6_a_decisions_toast_keeps_its_word_and_cuts_the_rule_first():
    n = notes()
    rule = "Never name a museum the sources do not support, " * 8
    text = f"Adopted: the writer now follows “{rule.strip()}”. Revert any time with /improve."
    said = n.toast(text)
    assert len(said) <= 200 and said.startswith("Adopted: the writer now follows “Never name")
    assert said.endswith("”. Revert any time with /improve.")
    assert n.toast("Declined. Short.") == "Declined. Short."


# ====================================================================== polish round 2 (re-review 1, R1 to R5)
@pytest.mark.parametrize("subject", ["", "Petra", "Nazca Lines", "Underground City of Derinkuyu",
                                     "Supercalifragilistic Expialidocious Extravaganza"])
@pytest.mark.parametrize("members", [1, 3])
def test_r1_a_deadline_line_says_closes_with_its_mark_and_never_a_bare_time(db, subject, members):
    """R1: a deadline's line has its item's own mark (rc99: the hourglass read as "loading"; ⏰ is "Review timed out"),
    and its deadline is kept with its word: the count goes first, then the kind; the name shortens and never goes."""
    n = notes()
    n.post(db, n.NEEDS, "top", "Carousel without a slot", "x", emoji="🖼", subject="Top", now=T0, due_at=T0 + 60)
    n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "x", emoji="🎬", subject=subject, now=T0 - 1,
           due_at=T0 + 11 * HOUR)
    for k in range(members - 1):
        n.post(db, n.NEEDS, f"to{k}", "Review timed out", "y", emoji="⏰", subject=subject or "Elsewhere",
               now=T0 - 9 * 86400 + k)
    line = also_waiting(render(db, T0)[0])[0]
    closes = n.due_text(T0 + 11 * HOUR, T0)
    shown = {"": "review", "Petra": "Petra", "Nazca Lines": "Nazca Lines"}.get(subject, "Derinkuyu")
    if subject.startswith("Super"):
        assert line == f"1. 🎬 Extravaganza · by {closes.split(' ', 1)[1]}", line   # the word of it that fits
    else:
        assert line.startswith(f"1. 🎬 {shown} · ") and line.endswith(f" · {closes}"), line
    assert n.tg_len(line) <= n.LIST_LINE and "⏰" not in line
    for rest in also_waiting(render(db, T0)[0])[1:]:
        assert rest.startswith(("2. ⏰", "3. ⏰"))                               # a timeout keeps its own ⏰


@pytest.mark.parametrize("subject, pin", [
    ("Underground City of Derinkuyu", "🎬 Underground City · review · {c}"),
    ("Nazca", "🎬 Review waiting · Nazca · {c}"),                              # fits whole: the event and deadline
])
def test_r2_a_lone_timed_items_pin_keeps_its_deadline_in_the_compact_form(db, subject, pin):
    n = notes()
    n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "x", emoji="🎬", subject=subject, now=T0,
           due_at=T0 + 11 * HOUR)
    head = lines_of(render(db, T0)[0])[0]
    closes = n.due_text(T0 + 11 * HOUR, T0, day=True)   # tomorrow: the head names the day (rc86 A8)
    assert head == pin.format(c=closes) and n.tg_len(head) <= n.HEADING_ROOM


def test_r2_the_carousels_pin_keeps_its_deadline(db):
    n = notes()
    post_all(db)
    head = lines_of(render(db)[0])[0]
    assert head == f"🖼 Lycurgus Cup · no slot · {n.due_text(DEADLINE, NOW)}"


def _dev_shape(db, now):
    """The development panel of 18 Dec (re-review 1): the Derinkuyu review and two timeouts, eight lone timeouts,
    photos, Nazca's two timeouts, Toxic Rivers' five, a release notice and one info."""
    n = notes()
    resend = [{"text": "Resend for review", "callback_data": "resend:x"}, {"text": "Details", "callback_data": "d:x"}]
    timed_out = ("No decision came within the review window, so nothing was posted. The render is kept: Resend for "
                 "review brings its card back, with its decision buttons.")
    ids = {}
    n.post(db, n.INFO, "info", "Back online", "Was down 1 h.", emoji="✅", now=now - 50)
    for k, subject in enumerate(["Ancient Persian Yakhchāls", "Dyatlov Pass Mystery", "Piri Reis Map of 1513",
                                 "Tunguska Event of 1908", "Dancing Plague of 1518", "Antikythera Mechanism",
                                 "Byzantine Greek Fire", "Ancient Skull Surgery"]):
        n.post(db, n.NEEDS, f"to:{k}", "Review timed out", timed_out, emoji="⏰", subject=subject, actions=resend,
               now=now - 3 * 86400 + k)
    for k in range(5):
        n.post(db, n.NEEDS, f"tox:{k}", "Test run failed", "Nothing was posted.", emoji="❌",
               subject="Toxic Rivers of China’s First Emperor", actions=resend, now=now - 2 * 86400 + k)
    for k in range(2):
        ids[f"nazca{k}"] = n.post(db, n.NEEDS, f"naz:{k}", "Review timed out", "\"The Desert Lines Drawn Before "
                                  "Flight 🦅\" (Nazca Desert) · 07 Dec 20:51\n" + timed_out, emoji="⏰",
                                  subject="Nazca Lines", actions=resend, now=now - 86400 + k)["id"]
    n.post(db, n.NEEDS, "photos", "Photo sets not ready", "Only 2 of 21 queued topics have photos ready.",
           emoji="🖼", now=now - 3600)
    n.post(db, n.NEEDS, "files", "A release changed files this host keeps", "Check them.", emoji="🗄",
           now=now - 3000)
    for k in range(2):
        ids[f"der{k}"] = n.post(db, n.NEEDS, f"der:{k}", "Review timed out", timed_out, emoji="⏰",
                                subject="Underground City of Derinkuyu", actions=resend, now=now - 5 * 86400 + k)["id"]
    n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "Closes at Sat 19 Dec 07:09 CST (08:09 EST audience).",
           emoji="🎬", subject="Underground City of Derinkuyu", now=now - 7200, due_at=now + 11 * HOUR,
           actions=[{"text": "🎬 Reviews", "callback_data": "creviews:"}])
    return ids


@pytest.mark.parametrize("member", ["der0", "nazca1"])
def test_r3_a_member_opened_alone_fits_one_phone_screen_on_the_dev_shapes(db, monkeypatch, member):
    """R3: opened alone from its group's page (32 and 33 lines on dev): its own verbs first, packed at most 4 a row
    and each label whole on a phone; ← Group, the arrows and info share one row where they fit."""
    n = notes()
    n.set_checks(db, True)
    ids = _dev_shape(db, time.time())
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{ids[member]}:o")
    text, rows = render(db, time.time())
    assert phone_height(text, rows) <= 30, (phone_height(text, rows), text, rows)
    assert labels(rows[:1])[0] == "Resend for review" and cbs(rows[:1])[0].startswith(f"n:{ids[member]}:")
    own = [b for row in rows for b in row if b["callback_data"].startswith(f"n:{ids[member]}:")]
    assert [b["text"] for b in own] == ["Resend for review", "Details", "Dismiss", "Later"]
    assert all(len(row) <= 4 and max(n.tg_len(b["text"]) for b in row) <= n.ROW_ROOM[len(row)]
               for row in rows if not all(b["text"].isdigit() for b in row))
    assert [["← Group", "▶"], ["🕘 Can wait (1)"]] == [labels([row]) for row in rows[-2:]]


def test_r4_an_item_back_for_a_booking_stays_out_of_later_when_the_booking_leaves(db):
    n = notes()
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_b", topic)
    item = n.post(db, n.NEEDS, "fail:run_b", "Run failed", "x", subject="Beta", run="run_b", now=T0)
    n.park(db, item["id"], 7 * 86400, now=T0)
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
                     "updated_at) VALUES ('run_b', 'reel', '2026-12-20T18:00:00', 'pending', '[]', '{}', 'x', 'x')")
    assert n.panel_items(db, T0 + 6)["needs"][0]["id"] == item["id"]          # back: its run is booked
    row = n.get(db, item["id"])
    assert row["parked_until"] is None and row["parked_sig"] is None          # for good
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'posted' WHERE run_id = 'run_b'")
    st = n.panel_items(db, T0 + 7)
    assert [i["id"] for i in st["needs"]] == [item["id"]] and st["later"] == []
    assert n.needs_count(db, T0 + 7) == 1


# ====================================================================== round 3 (operator, 2026-12-19)
# A Needs-you item whose run a newer run of the same topic replaced (in a usable state) is shown in Info, live from the
# runs table; group pages show each member's own buttons where the page fits one phone screen.
TIMED_OUT = ("No decision came within the review window, so nothing was posted. The render is kept: Resend for "
             "review brings its card back, with its decision buttons.")
FAILED = ("Nothing was posted. Re-render continues from where it stopped, keeping the fact-checked script and the "
          "paid voice.")


def _resend(k):
    return [{"text": "Resend for review", "callback_data": f"resend:{k}"},
            {"text": "Details", "callback_data": f"chist:{k}"}]


def _rerender(k):
    return [{"text": "Re-render", "callback_data": f"rerender:{k}"}, {"text": "Details", "callback_data": f"chist:{k}"}]


def _runs(db, topic, specs):
    """Runs of one topic, oldest first: (run_id, status, created_at as written)."""
    for run_id, status, at in specs:
        db.create_run(run_id, topic)
        db.update_run(run_id, status)
        with db._conn() as conn:
            conn.execute("UPDATE runs SET created_at = ? WHERE run_id = ?", (at, run_id))


def _topics(db, k):
    return [t["id"] for t in db.list_all_topics()[:k]]


def _derinkuyu(db, now):
    """Dev, 18 Dec: run 73 waits for review; the timed-out runs 68 and 72 of the same topic were replaced."""
    n = notes()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_d66", "regenerate", "2026-12-09T11:06:39+00:00"),
                      ("run_d67", "simulated", "2026-12-09T14:14:50+00:00"),
                      ("run_d68", "pending_approval", "2026-12-13T16:58:56+00:00"),
                      ("run_d72", "pending_approval", "2026-12-14T07:28:48+00:00"),
                      ("run_d73", "pending_approval", "2026-12-19T00:13:30+00:00")])
    subject = "Underground City of Derinkuyu"
    ids = {"d68": n.post(db, n.NEEDS, "fail:run_d68", "Review timed out", TIMED_OUT, emoji="⏰", subject=subject,
                         run="run_d68", actions=_resend(68), now=now - 5 * 86400)["id"],
           "d72": n.post(db, n.NEEDS, "fail:run_d72", "Review timed out", TIMED_OUT, emoji="⏰", subject=subject,
                         run="run_d72", actions=_resend(72), now=now - 4 * 86400)["id"],
           "d73": n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "Closes at Sat 19 Dec 07:09 CST.",
                         emoji="🎬", subject=subject, run="run_d73", due_at=now + 11 * HOUR, now=now - 7200,
                         actions=[{"text": "🎬 Reviews", "callback_data": "creviews:"}])["id"]}
    return ids


def _dodecahedra_and_toxic(db, now):
    """Dev, 18 Dec: Roman Dodecahedra's newest run 91 failed, so its timed-out run 87 stays (and the older failed
    75 is replaced by 87); Toxic Rivers' failed 81, 85, 89 are replaced by the timed-out 106, which stays with 105."""
    n = notes()
    dodec, toxic = _topics(db, 3)[1:]
    _runs(db, dodec, [("run_r75", "failed", "2026-12-09T19:57:22+00:00"),
                      ("run_r87", "pending_approval", "2026-12-10T04:25:56+00:00"),
                      ("run_r91", "failed", "2026-12-11T02:49:24+00:00")])
    _runs(db, toxic, [("run_t81", "failed", "2026-12-09T22:03:26+00:00"),
                      ("run_t85", "failed", "2026-12-10T05:06:26+00:00"),
                      ("run_t89", "failed", "2026-12-10T23:04:44+00:00"),
                      ("run_t106", "pending_approval", "2026-12-11T00:53:56+00:00"),
                      ("run_t108", "regenerate", "2026-12-13T23:25:01+00:00"),
                      ("run_t105", "failed", "2026-12-14T03:32:04+00:00")])
    ids = {}
    for key, title, emoji, subject, acts, age in (
            ("r75", "Test run failed", "❌", "Roman Dodecahedra", _rerender(59), 9),
            ("r87", "Review timed out", "⏰", "Roman Dodecahedra", _resend(62), 8),
            ("r91", "Test run failed", "❌", "Roman Dodecahedra", _rerender(66), 7),
            ("t81", "Test run failed", "❌", "Toxic Rivers of China’s First Emperor", _rerender(1), 9),
            ("t85", "Test run failed", "❌", "Toxic Rivers of China’s First Emperor", _rerender(2), 8.5),
            ("t89", "Test run failed", "❌", "Toxic Rivers of China’s First Emperor", _rerender(3), 8.2),
            ("t106", "Review timed out", "⏰", "Toxic Rivers of China’s First Emperor", _resend(65), 8),
            ("t105", "Test run failed", "❌", "Toxic Rivers of China’s First Emperor", _rerender(71), 4)):
        ids[key] = n.post(db, n.NEEDS, f"fail:run_{key}", title, TIMED_OUT if "timed" in title else FAILED,
                          emoji=emoji, subject=subject, run=f"run_{key}", actions=acts, now=now - age * 86400)["id"]
    return ids


def _agree(db, now):
    """The header, needs_count and the open entry all say the same; the ring line counts what it rings for."""
    from src.telegram_layout import alert_text
    n = notes()
    text, _ = render(db, now)
    count = n.needs_count(db, now)
    assert lines_of(text)[1].startswith(f"🔔 {count} need") or (count == 0 and "Nothing needs you" in text), text
    st = n.panel_items(db, now)
    assert len(st["needs"]) == count
    waiting = n.pending_pushes(db)
    assert not {i["id"] for i in waiting} & {i["id"] for i in st["info"] if i.get("replaced_by")}
    if len(waiting) > 1:   # rc92: the newest by name, and how many others
        assert alert_text(waiting).endswith(f", and {len(waiting) - 1} more")
    return count


def test_rr_derinkuyu_the_replaced_timeouts_move_to_info_and_no_group_remains(db, monkeypatch):
    n = notes()
    now = time.time()
    ids = _derinkuyu(db, now)
    st = n.panel_items(db, now)
    assert [i["id"] for i in st["needs"]] == [ids["d73"]]                     # the review alone: no group
    assert {i["id"] for i in st["info"]} == {ids["d68"], ids["d72"]}
    assert _agree(db, now) == 1
    head = lines_of(render(db, now)[0])[0]
    assert "(+" not in head and head.startswith("🎬 ")
    key, k68, k72 = (db.run_key(r) for r in ("run_d73", "run_d68", "run_d72"))
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:i1")
    info = n.plain(render(db, time.time())[0])
    lines = info.splitlines()[2:]
    assert len(lines) == 2 and len(set(ln.split(". ", 1)[1] for ln in lines)) == 2, info   # M3: never the same
    assert any(ln.endswith(f" {k68} → {key}") for ln in lines) and any(ln.endswith(f" {k72} → {key}") for ln in lines)
    assert all(n.tg_len(ln) <= n.LIST_LINE for ln in lines)
    assert "Dismiss all info" not in labels(render(db, time.time())[1])        # Needs you is never cleared in bulk
    tap(bot, f"n:{ids['d68']}")                                                  # its own page, its own buttons
    text, rows = render(db, time.time())
    head = n.plain(text).split("\n")[0]   # its subject (cut at words), kind, its own run and the run that replaced it
    assert head.startswith("⏰ Underground") and head.endswith(f" · timed out · run {k68} → {key}"), head
    assert n.tg_len(head) <= n.HEADING_ROOM
    assert f"Run {key}, a newer run of this topic, replaced run {k68}" in n.plain(text)
    assert n.plain(text).count(f"{k68} → {key}") == 1                            # said once, in the heading
    own = [b["callback_data"] for row in rows for b in row if b["callback_data"].startswith(f"n:{ids['d68']}:")]
    assert labels([[b for row in rows for b in row if b["callback_data"] in own]]) == [
        "Resend for review", "Details", "Dismiss"]                               # kept and reachable, no Later
    for item in ids.values():
        row = n.get(db, item)
        assert row["state"] == n.OPEN                                            # never closed


def test_rr_dodecahedra_stays_when_the_newest_run_failed_and_toxic_keeps_its_live_two(db):
    n = notes()
    now = time.time()
    ids = _dodecahedra_and_toxic(db, now)
    st = n.panel_items(db, now)
    needs = {i["id"] for i in st["needs"]}
    assert needs == {ids["r87"], ids["r91"], ids["t106"], ids["t105"]}
    assert {i["id"]: i["replaced_by"] for i in st["info"]} == {
        ids["r75"]: db.run_key("run_r87"), ids["t81"]: db.run_key("run_t106"), ids["t85"]: db.run_key("run_t106"),
        ids["t89"]: db.run_key("run_t106")}
    assert [len(e) for e in st["entries"]] == [2, 2]                            # two groups of two
    assert _agree(db, now) == 4


@pytest.mark.parametrize("status", ["failed", "rejected", "cancelled", "regenerate", "timeout"])
def test_rr_a_newer_run_that_does_not_go_on_brings_the_old_item_back_at_once(db, status):
    n = notes()
    now = time.time()
    ids = _derinkuyu(db, now)
    before = {i: n.get(db, i) for i in ids.values()}
    rev = n.revision(db)
    assert _agree(db, now) == 1
    db.update_run("run_d73", status)
    st = n.panel_items(db, now + 1)
    assert ids["d72"] in {i["id"] for i in st["needs"]}                         # back, counted again
    assert {i["id"]: i["replaced_by"] for i in st["info"]} == {ids["d68"]: db.run_key("run_d72")}   # 72 replaces 68
    assert _agree(db, now + 1) == 2
    for item, row in before.items():
        after = n.get(db, item)
        assert (after["created_at"], after["updated_at"], after["state"]) == (
            row["created_at"], row["updated_at"], row["state"])                 # nothing written
    assert n.revision(db) == rev                                                # nothing rings or moves for it


def test_rr_a_replaced_item_does_not_ring_while_replaced_and_rings_when_it_comes_back(db):
    """L1: a replaced item is left out at send time only; its alert is never written off, so when the newer run
    fails it comes back to Needs you and rings. An alert sent for other items meanwhile leaves its flag."""
    n = notes()
    now = time.time()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_a", "pending_approval", "2026-12-13T10:00:00+00:00"),
                      ("run_b", "pending_approval", "2026-12-14T10:00:00+00:00")])
    old = n.post(db, n.NEEDS, "fail:run_a", "Review timed out", TIMED_OUT, emoji="⏰", subject="X", run="run_a",
                 now=now)
    other = n.post(db, n.NEEDS, "preflight", "Backups need attention", "x", now=now + 1)
    assert n.get(db, old["id"])["push_pending"]
    waiting = n.pending_pushes(db)
    assert [p["id"] for p in waiting] == [other["id"]]
    assert n.get(db, old["id"])["push_pending"]                                  # nothing written for it
    n.clear_pushes(db, [p["id"] for p in waiting])                               # the alert for the others went
    assert n.get(db, old["id"])["push_pending"] and not n.get(db, other["id"])["push_pending"]
    db.update_run("run_b", "failed")                                             # the newer run does not go on
    assert [p["id"] for p in n.pending_pushes(db)] == [old["id"]]                # back in Needs you: it rings
    assert n.needs_count(db, now + 2) == 2


@pytest.mark.parametrize("environment, moved", [("development", True), ("production", False)])
def test_rr_a_dry_runs_simulated_run_replaces_off_production_only(db, monkeypatch, environment, moved):
    from src import config
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
    n = notes()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_a", "pending_approval", "2026-12-13T10:00:00+00:00"),
                      ("run_b", "simulated", "2026-12-14T10:00:00+00:00")])
    item = n.post(db, n.NEEDS, "fail:run_a", "Review timed out", TIMED_OUT, emoji="⏰", subject="X", run="run_a")
    assert (item["id"] not in {i["id"] for i in n.panel_items(db, time.time())["needs"]}) is moved


def test_rr_an_item_with_no_run_or_an_unknown_run_is_never_replaced(db):
    n = notes()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_b", "pending_approval", "2026-12-14T10:00:00+00:00")])
    a = n.post(db, n.NEEDS, "preflight", "Backups need attention", "x")
    b = n.post(db, n.NEEDS, "fail:gone", "Run failed", "x", subject="X", run="run_not_in_runs")
    assert {i["id"] for i in n.panel_items(db, time.time())["needs"]} == {a["id"], b["id"]}
    assert _agree(db, time.time()) == 2


# ------------------------------------------------------------------ group pages: each member's own buttons
@pytest.mark.parametrize("group", ["Roman Dodecahedra", "Toxic Rivers"])
def test_rg_a_real_two_member_group_shows_each_members_own_buttons_and_fits(db, monkeypatch, group):
    n = notes()
    n.set_checks(db, True)
    now = time.time()
    ids = _dodecahedra_and_toxic(db, now)
    entry = next(e for e in n.panel_items(db, now)["entries"] if str(e[0]["subject"]).startswith(group))
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"np:g{n.group_ref(n.group_key(entry[0]))}")
    text, rows = render(db, time.time())
    assert phone_height(text, rows) <= 30, (phone_height(text, rows), text)
    assert all(len(row) <= 4 and all(len(b["text"]) <= 28 for b in row) for row in rows)
    assert rows[-2] == [{"text": n.circled(k), "callback_data": f"n:{m['id']}:o"}             # M2: ① ② open each
                        for k, m in enumerate(entry, 1)]                                         # member alone
    for k, member in enumerate(entry, 1):
        mine = [b for row in rows for b in row if b["callback_data"].startswith(f"n:{member['id']}:")
                and not b["callback_data"].endswith(":o")]
        verbs = [a["text"] for a in member["actions"]] + ["Dismiss", "Later"]
        assert [b["text"] for b in mine] == [f"{n.circled(k)} {v}" for v in verbs]   # every verb, its own number
        own = [row for row in rows if any(b in mine for b in row)]
        two = all(n.tg_len(b["text"]) <= n.ROW_ROOM[2] for b in mine)            # L5: four verbs 2 + 2, never 3 + 1;
        assert [len(row) for row in own] == ([2, 2] if two else [1, 3]), own    # a label too long for two: 1 + 3
        assert lines_of(text)[2 + k].startswith(n.circled(k))
    assert ids  # (the shapes are the dev ones)


def test_rg_an_inline_button_acts_on_its_own_member(db, monkeypatch):
    n = notes()
    now = time.time()
    ids = _dodecahedra_and_toxic(db, now)
    entry = next(e for e in n.panel_items(db, now)["entries"] if str(e[0]["subject"]).startswith("Toxic"))
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"np:g{n.group_ref(n.group_key(entry[0]))}")
    _, rows = render(db, time.time())
    second = entry[1]["id"]
    dismiss = next(b for row in rows for b in row if b["text"] == f"{n.circled(2)} Dismiss")
    assert dismiss["callback_data"] == f"n:{second}:x"
    tap(bot, dismiss["callback_data"])
    assert n.get(db, second)["state"] == n.DISMISSED and n.get(db, entry[0]["id"])["state"] == n.OPEN
    assert ids


def test_rg_a_group_too_long_for_one_screen_falls_back_to_the_numbered_list(db, monkeypatch):
    n = notes()
    long = "Rejected, can be made again"
    for k in range(6):
        n.post(db, n.NEEDS, f"long:{k}", long, FAILED, emoji="🔁", subject="The Cup That Shifts from Green to Red",
               actions=[{"text": "🔁 Make it again with notes", "callback_data": f"regen:{k}"},
                        {"text": "Read the reviewer's notes", "callback_data": f"notes:{k}"}], now=T0 + k)
    entry = n.panel_items(db, time.time())["entries"][0]
    bot, _ = make_bot(db, monkeypatch)
    ref = n.group_ref(n.group_key(entry[0]))
    seen = []
    for page in (1, 2):                                                       # five a page, ◀ ▶
        tap(bot, f"np:g{ref}" + ("" if page == 1 else str(page)))
        text, rows = render(db, time.time())
        assert phone_height(text, rows) <= 30
        seen += [int(cb.split(":")[1]) for cb in cbs(rows) if cb.endswith(":o")]
    assert seen == [i["id"] for i in entry]                                  # every member its Open, in order
    inline = n._group_inline(n.panel_items(db, time.time()), entry, "📂 x\n🔔 6 need you\n\n", time.time(), None)
    assert inline is None


# ====================================================================== fix round 4 (REVIEW-R3-PANEL-3, 2026-12-19)
def _two_runs(db, newer="approved"):
    """One topic: run_a, then the newer run_b in `newer` (a state that replaces run_a's items)."""
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_a", "pending_approval", "2026-12-13T10:00:00+00:00"),
                      ("run_b", newer, "2026-12-14T10:00:00+00:00")])
    return topic


@pytest.mark.parametrize("key, title, extra", [
    ("post-failed:7", "Carousel without a slot", {"due_at": DEADLINE}),            # a deadline
    ("fail:run_a", "Run failed", {"slot": True}),                                   # a booked slot it holds up
    ("post-failed:8", "Instagram not posted", {}),                                  # publication outcomes (L4)
    ("unconfirmed:run_a", "Did it post?", {}),
    ("cond:unconfirmed:run_a", "Did it post?", {}),
    ("cond:notposted:run_a", "Not posted", {}),
    ("cond:booking-unknown:9", "TikTok may be live", {}),
    ("cond:reviews", "Review waiting", {}),                                         # a review: a live decision
], ids=["deadline", "booked-slot", "post-failed", "unconfirmed", "cond-unconfirmed", "notposted", "booking-unknown",
        "reviews"])
def test_m1_a_timed_or_publication_item_is_never_replaced(db, key, title, extra):
    """M1, L4: the replaced-run rule moves only an item about a render. An item with a deadline or a booked slot,
    and a publication outcome, stay in Needs you with their 🖼, counted by the header, needs_count, the push alert
    and _retain alike, while a newer run of their topic is in play."""
    n = notes()
    _two_runs(db)
    if extra.get("slot"):
        with db._conn() as conn:
            conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, "
                         "created_at, updated_at) VALUES ('run_a', 'reel', '2026-12-20T18:00:00', 'pending', '[]', "
                         "'{}', 'x', 'x')")
    item = n.post(db, n.NEEDS, key, title, "x", emoji="⚠️", subject="Lycurgus Cup", run="run_a",
                  due_at=extra.get("due_at"), now=T0)
    plain = n.post(db, n.NEEDS, "fail:run_a:render", "Run failed", "x", emoji="❌", subject="Lycurgus Cup",
                   run="run_a", now=T0 + 1)          # its render's item is replaced, unless the run holds a slot
    stays = [item["id"], plain["id"]] if extra.get("slot") else [item["id"]]
    st = n.panel_items(db, NOW)
    assert sorted(i["id"] for i in st["needs"]) == sorted(stays)
    assert [i["id"] for i in st["info"] if i.get("replaced_by")] == ([] if extra.get("slot") else [plain["id"]])
    assert n.needs_count(db, NOW) == len(stays) and _agree(db, NOW) == len(stays)
    assert item["id"] in {p["id"] for p in n.pending_pushes(db)}
    if extra.get("due_at"):
        assert n.plain(render(db)[0]).splitlines()[0].endswith(n.due_text(DEADLINE, NOW)), render(db)[0]


def test_m1_resending_a_replaced_review_then_approving_the_newer_run_keeps_the_review_in_needs_you(db, monkeypatch):
    """The reviewer's reachable sequence (E9): run 72's review timed out and run 73, newer, waits for review, so
    72's item is in Info. The operator resends 72 from that page, then approves 73. The reviews condition now names
    72, the only review waiting, with its deadline: it is in Needs you, on top, never in Info."""
    from src import notice_conditions
    n = notes()
    now = time.time()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_d72", "pending_approval", "2026-12-14T07:28:48+00:00"),
                      ("run_d73", "pending_approval", "2026-12-19T00:13:30+00:00")])
    old = n.post(db, n.NEEDS, "fail:run_d72", "Review timed out", TIMED_OUT, emoji="⏰",
                 subject="Underground City of Derinkuyu", run="run_d72", actions=_resend(72), now=now - 4 * 86400)
    assert old["id"] in {i["id"] for i in n.panel_items(db, now)["info"]}            # replaced by 73
    monkeypatch.setattr(notice_conditions, "current", lambda db_: notice_conditions._reviews(db_))
    db.record_approval("run_d73", topic, window_seconds=6 * HOUR)
    db.update_approval_decision("run_d73", "approved")                              # 73 approved
    db.update_run("run_d73", "approved")
    db.record_approval("run_d72", topic, window_seconds=11 * HOUR)                  # 72 resent for review
    n.close_key(db, "fail:run_d72", n.HANDLED)
    notice_conditions.sync(db, now)
    review = n.open_item(db, "cond:reviews")
    assert review["run_id"] == "run_d72" and review["due_at"]                        # the review closes
    st = n.panel_items(db, now)
    assert [i["id"] for i in st["needs"]] == [review["id"]] and not st["info"]
    assert _agree(db, now) == 1
    assert n.due_text(review["due_at"], now, day=True) in lines_of(render(db, now)[0])[0]   # its day when not today
    assert n.refusal(review, {}, now) == "It has a deadline: it stays in Needs you."


def test_m2_an_inline_group_pages_number_opens_its_member_alone_with_its_text(db, monkeypatch):
    """M2: the inline page's ① ② row opens each member by itself: its body (why it failed, what to do), its own
    buttons and ← Group. The page stays within one phone screen."""
    n = notes()
    n.set_checks(db, True)
    now = time.time()
    _dodecahedra_and_toxic(db, now)
    entry = next(e for e in n.panel_items(db, now)["entries"] if str(e[0]["subject"]).startswith("Toxic"))
    bot, _ = make_bot(db, monkeypatch)
    group = f"np:g{n.group_ref(n.group_key(entry[0]))}"
    tap(bot, group)
    text, rows = render(db, time.time())
    assert n.screen_lines(text, rows) <= n.SCREEN_LINES and phone_height(text, rows) <= 30
    second = next(b for row in rows for b in row if b["text"] == n.circled(2))
    tap(bot, second["callback_data"])
    text, rows = render(db, time.time())
    body = FAILED if entry[1]["title"] == "Test run failed" else TIMED_OUT
    assert body.split(".")[0] in n.plain(text)                                       # its own text
    assert {"text": "← Group", "callback_data": group} in [b for row in rows for b in row]
    assert any(b["callback_data"].startswith(f"n:{entry[1]['id']}:") for row in rows for b in row)


@pytest.mark.parametrize("subject, rival, shown", [
    ("Roman Dodecahedra", "Roman Self-Healing Concrete", "Roman Dodecahedra"),        # dev's: never "Roman"
    ("Roman Self-Healing Concrete", "Roman Dodecahedra", "Self-Healing"),             # its distinct words
    ("Underground City of Derinkuyu", "", "Underground City"),                        # no rival: whole words
])
def test_m3_a_replaced_line_names_its_own_run_and_a_name_no_other_open_topic_shares(subject, rival, shown):
    """M3: "<name> · run 59 → 62", or "59 → 62" where room is short; the name is never a cut another open topic
    starts with."""
    n = notes()
    item = {"emoji": "❌", "title": "Test run failed", "subject": subject, "replaced_by": "62", "replaced_run": "59",
            "rivals": n.rivals(subject, {subject, rival})}
    line = n.plain(n.replaced_line(7, item))
    assert line.startswith(f"7. ❌ {shown} · ") and line.endswith("59 → 62"), line
    assert n.tg_len(line) <= n.LIST_LINE
    if rival:
        name = line[len("7. ❌ "):].split(" · ")[0]
        assert not rival.casefold().startswith(name.casefold() + " ")


def test_m3_on_the_dev_shape_roman_is_never_cut_to_one_shared_word_and_toxic_items_differ(db, monkeypatch):
    n = notes()
    now = time.time()
    ids = _dodecahedra_and_toxic(db, now)
    n.post(db, n.NEEDS, "gate:run_roman", "Blocked at the release gate", "not approved", emoji="⛔",
           subject="Roman Self-Healing Concrete", now=now - 21 * 86400)
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, "np:i1")
    lines = n.plain(render(db, time.time())[0]).splitlines()[2:]
    roman = [ln for ln in lines if "❌ Roman" in ln]
    assert roman and all("Roman Dodecahedra" in ln for ln in roman), lines
    toxic = [ln.split(". ", 1)[1] for ln in lines if "Toxic" in ln]
    assert len(toxic) == 3 and len(set(toxic)) == 3, toxic                          # its own runs: never the same
    heads = set()
    for key in ("t81", "t85", "t89"):
        tap(bot, f"n:{ids[key]}")
        heads.add(n.plain(render(db, time.time())[0]).split("\n")[0])
    assert len(heads) == 3 and all(f"run {db.run_key('run_' + k)} → " in " ".join(heads) for k in ("t81", "t89"))


def test_l2_the_count_and_the_header_agree_when_the_runs_change_between_them(db, monkeypatch):
    """L2: draw_notifications reads the runs once for the count it keeps (SEEN_NEEDS) and the panel it draws. A run
    that changes between the two (the newer run fails) moves nothing until the next draw."""
    from src import notifications
    n = notes()
    now = time.time()
    _derinkuyu(db, now)
    bot, fake = make_bot(db, monkeypatch)
    bot.layout.ensure()
    real = notifications.needs_count

    def count_then_the_run_fails(*a, **kw):
        out = real(*a, **kw)
        db.update_run("run_d73", "failed")
        return out
    monkeypatch.setattr(notifications, "needs_count", count_then_the_run_fails)
    n.set_view(db, tapped=now)
    bot.layout.draw_notifications(now=now, force=True)
    seen = int(db.get_setting(n.SEEN_NEEDS_KEY) or 0)
    text = bot.layout._drawn["notifications"][0]
    assert seen == 1 and lines_of(text)[1] == "🔔 1 needs you", (seen, text)
    monkeypatch.setattr(notifications, "needs_count", real)
    bot.layout.draw_notifications(now=now + 10, force=True)                          # the next draw has both
    assert int(db.get_setting(n.SEEN_NEEDS_KEY)) == 2                              # the review and run 72's
    assert lines_of(bot.layout._drawn["notifications"][0])[1] == "🔔 2 need you"


def test_l5_four_verbs_pack_two_and_two():
    n = notes()
    verbs = [{"text": f"① {v}", "callback_data": v} for v in ("Re-render", "Details", "Dismiss", "Later")]
    assert [len(r) for r in n.pack(verbs)] == [2, 2]
    assert [len(r) for r in n.pack(verbs[:3])] == [3]


def test_l6_later_is_refused_for_a_deadline_or_a_booking_only(db, monkeypatch):
    """L6: the refusal names the real reason; the reviews with neither a deadline nor a booking may go Later."""
    n = notes()
    rev = n.post(db, n.NEEDS, "cond:reviews", "Review waiting", "Waiting for you.", subject="Gamma", now=T0)
    item = n.get(db, rev["id"])
    assert not n.timed(item, {}) and n.refusal(item, {}, NOW) == ""
    bot, _ = make_bot(db, monkeypatch)
    tap(bot, f"n:{rev['id']}")
    assert "Later" in labels(render(db, time.time())[1])
    tap(bot, f"n:{rev['id']}:l1")
    assert n.get(db, rev["id"])["parked_until"]
    both = {**item, "due_at": DEADLINE, "run_id": "run_x"}
    assert n.refusal(both, {"run_x": DEADLINE - HOUR}, NOW) == "It has a deadline: it stays in Needs you."
    booked = {**item, "run_id": "run_x"}
    assert n.refusal(booked, {"run_x": DEADLINE}, NOW).startswith("Its run is booked for ")


def test_l7_a_replaced_item_takes_no_room_from_info_nor_from_restore(db, monkeypatch):
    """L7: replaced items show in Info and never fill the panel: _retain keeps KEEP info items beside them, and
    Restore is not refused as full for them."""
    n = notes()
    monkeypatch.setattr(n, "KEEP", 3)
    _two_runs(db)
    for k in range(3):
        n.post(db, n.NEEDS, f"fail:run_a:{k}", "Run failed", "x", subject="X", run="run_a", now=T0 + k)
    kept = [n.post(db, n.INFO, f"i{k}", f"Info {k}", "x", now=T0 + 10 + k)["id"] for k in range(2)]
    assert all(n.get(db, i)["state"] == n.OPEN for i in kept)                        # not dropped for room
    n.close(db, kept[0], n.DISMISSED)
    assert n.restore(db, kept[0]) == n.RESTORED
    db.update_run("run_b", "failed")                                                 # back in Needs you: full
    n.close(db, kept[0], n.DISMISSED)
    assert n.restore(db, kept[0]) == n.PANEL_FULL


# ====================================================================== round 4 re-review (N1, N2)
@pytest.mark.parametrize("key, title, own", [
    ("short:run_a", "Short not confirmed", "published"),              # the Short re-post rule's case
    ("short:run_a", "Short not confirmed", "publishing"),
    ("tiktok-not-booked:run_a", "TikTok not booked", "published"),
    ("posted:run_a", "Posted with problems", "published"),
    ("fbtext:5", "Text post not posted", "published"),                # a lane item with no booking left
    ("fbphoto:6", "Photo card not posted", "published"),
    ("fail:run_a", "Upload outcome unknown", "publish_unknown"),      # the worker deadline's own notice
    ("tiktok-not-booked:run_a", "TikTok not booked", "approved"),     # R5-L1: approved, its bookings all blocked
    ("short:run_a", "Short not confirmed", "scheduled"),
], ids=["short", "short-publishing", "tiktok-not-booked", "posted-with-problems", "fbtext", "fbphoto",
        "fail-publish-unknown", "approved-bookings-blocked", "short-scheduled"])
def test_n1_an_item_whose_own_run_is_posting_or_posted_is_never_replaced(db, key, title, own):
    """N1: an item about a run whose own posting is under way, done or of unknown outcome is about its live state on
    the platforms, whatever its key: it stays in Needs you while a newer published run of its topic exists. A render's
    item of a run that never posted is still replaced (the control)."""
    n = notes()
    [topic] = _topics(db, 1)
    _runs(db, topic, [("run_x", "failed", "2026-12-12T10:00:00+00:00"),
                      ("run_a", own, "2026-12-13T10:00:00+00:00"),
                      ("run_b", "published", "2026-12-14T10:00:00+00:00")])
    if own == "approved":   # R5-L1: its bookings are all blocked, so no pending slot makes the item timed
        with db._conn() as conn:
            for kind in ("reel", "tiktok"):
                conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, "
                             "created_at, updated_at) VALUES ('run_a', ?, '2026-12-20T18:00:00', 'blocked', '[]', "
                             "'{}', 'x', 'x')", (kind,))
        assert n.upcoming_slots(db) == {}
    item = n.post(db, n.NEEDS, key, title, "x", emoji="⚠️", subject="Lycurgus Cup", run="run_a", now=T0)
    control = n.post(db, n.NEEDS, "fail:run_x", "Run failed", "x", emoji="❌", subject="Lycurgus Cup", run="run_x",
                     now=T0 + 1)
    st = n.panel_items(db, NOW)
    assert [i["id"] for i in st["needs"]] == [item["id"]]
    assert [i["id"] for i in st["info"] if i.get("replaced_by")] == [control["id"]]
    assert n.needs_count(db, NOW) == 1 and _agree(db, NOW) == 1
    assert item["id"] in {p["id"] for p in n.pending_pushes(db)}


def test_n2_one_tick_draws_and_rings_from_one_snapshot(db, monkeypatch):
    """N2: a tick's draw and push alert share one read of the runs, so the alert's count is the pin's."""
    from src import notifications
    _derinkuyu(db, time.time())
    bot, _ = make_bot(db, monkeypatch)
    bot.layout.ensure()
    real, calls = notifications.snapshot, []
    monkeypatch.setattr(notifications, "snapshot", lambda *a, **kw: calls.append(1) or real(*a, **kw))
    assert bot.layout.tick(force=True)
    assert len(calls) == 1, calls                                                 # not one for each
