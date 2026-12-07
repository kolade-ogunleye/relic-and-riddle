"""QF-153 (operator-approved, 2026-12-03): the notifications panel's item page.

A. No position line ("Needs you · N of M" / "Info · N of M") under the header: it read as a second count, and
   nothing on the page acted on it. The page is the header, a blank line, then the item.
B. ◀ / ▶ in the "← Back to list" row: the list's order (Needs you newest first, then Info newest first, across the
   sections), only the arrows that lead somewhere, no ⏮/⏭. Back opens the list page that holds the item shown.
   A step is the list's own "n:<item>" tap, so a neighbour that closed before the tap gets the closed-item page.

Nothing here calls Telegram."""
import json
import re

import pytest

from tests.test_ui01a_notifications_panel import make_bot, notes, tap

T0 = 1_000_000.0
NOW = T0 + 600
BACK = "← Back to list"


def post(db, needs=0, info=0, t0=T0):
    """Info posted after Needs you, so the panel's order (sections first) differs from the time order."""
    n = notes()
    for k in range(needs):
        n.post(db, n.NEEDS, f"n{k}", f"Needs {k}", "Something to act on.", emoji="❌",
               actions=[{"text": "Try again", "callback_data": f"retry:r{k}"}], now=t0 + k)
    for k in range(info):
        n.post(db, n.INFO, f"i{k}", f"Info {k}", "A line of info.", emoji="📮", now=t0 + 100 + k)
    return n.open_items(db)


def page_for(db, item, came_from=1):
    n = notes()
    n.set_view(db, came_from, item["id"], came_from, tapped=NOW)
    return n.render(db, now=NOW)


def back(page):
    return {"text": BACK, "callback_data": f"np:{page}"}


def prev_(item):
    return {"text": "◀", "callback_data": f"n:{item['id']}"}


def next_(item):
    return {"text": "▶", "callback_data": f"n:{item['id']}"}


# ------------------------------------------------------------------ A: no position line
@pytest.mark.parametrize("needs, info, index", [(2, 1, 0), (2, 1, 1), (2, 1, 2), (1, 0, 0), (0, 3, 1)])
def test_the_item_page_has_no_position_line(db, needs, info, index):
    n = notes()
    items = post(db, needs, info)
    item = items[index]
    text, _ = page_for(db, item)
    head = text.split("\n\n", 1)[0]
    assert head == n.header(needs, info)                         # the header alone, then a blank line
    assert text.split("\n\n", 1)[1].startswith(n._heading(item))  # then the item
    assert not re.search(r"\b\d+ of \d+\b", text)
    assert "Needs you ·" not in text.replace(head, "") and "<i>Info ·" not in text


def test_the_pin_strip_reads_header_then_the_item(db):
    n = notes()
    n.post(db, n.NEEDS, "gate:r", "Blocked at the release gate", "Not approved.", emoji="⛔", now=T0)
    n.post(db, n.NEEDS, "timeout:r", "Review timed out", "Nothing was posted.", emoji="⏰", now=T0 - 5)
    text, _ = page_for(db, n.open_items(db)[0])
    strip = " · ".join(ln for ln in n.plain(text).splitlines() if ln.strip())
    assert strip.startswith("🔔 2 need you · ⛔ Blocked at the release gate")


# ------------------------------------------------------------------ B: the navigation row
def test_one_open_item_has_only_back(db):
    item = post(db, needs=1)[0]
    _, rows = page_for(db, item)
    assert rows[-1] == [back(1)]
    assert [b["text"] for b in rows[0]] == ["Try again", "Dismiss"]


def test_first_middle_and_last_of_three(db):
    a, b, c = post(db, needs=2, info=1)
    assert page_for(db, a)[1][-1] == [back(1), next_(b)]
    assert page_for(db, b)[1][-1] == [prev_(a), back(1), next_(c)]
    assert page_for(db, c)[1][-1] == [prev_(b), back(1)]


def test_two_items_first_and_last(db):
    a, b = post(db, needs=1, info=1)
    assert page_for(db, a)[1][-1] == [back(1), next_(b)]
    assert page_for(db, b)[1][-1] == [prev_(a), back(1)]


def test_the_arrows_follow_the_list_order_across_needs_you_and_info(db):
    n = notes()
    items = post(db, needs=2, info=2)   # info is newer, yet listed after Needs you
    assert [i["section"] for i in items] == [n.NEEDS, n.NEEDS, n.INFO, n.INFO]
    assert [i["title"] for i in items] == ["Needs 1", "Needs 0", "Info 1", "Info 0"]
    walked, item = [], items[0]
    while True:
        walked.append(item["id"])
        row = page_for(db, item)[1][-1]
        step = [x for x in row if x["text"] == "▶"]
        if not step:
            break
        item = n.get(db, int(step[0]["callback_data"].split(":")[1]))
    assert walked == [i["id"] for i in items]
    last_need, first_info = items[1], items[2]
    assert page_for(db, first_info)[1][-1][0] == prev_(last_need)
    assert page_for(db, last_need)[1][-1][-1] == next_(first_info)


def test_no_arrow_in_an_action_row_and_no_skip_arrows(db):
    for item in post(db, needs=3, info=4):
        _, rows = page_for(db, item)
        for row in rows[:-1]:
            assert not any(b["text"] in {"◀", "▶", "⏮", "⏭"} or b["callback_data"].startswith("np:") for b in row)
        assert not any(b["text"] in {"⏮", "⏭"} for b in rows[-1])
        for row in rows:
            for b in row:
                assert len(b["callback_data"].encode()) <= 64 and len(b["text"]) <= 28


def test_back_opens_the_page_that_holds_the_item_shown(db):
    n = notes()
    items = post(db, needs=3, info=4)
    book = n.pages(items, NOW)
    assert [len(p) for p in book] == [5, 2]
    fifth, sixth = items[4], items[5]
    _, rows = page_for(db, fifth, came_from=1)
    assert rows[-1] == [prev_(items[3]), back(1), next_(sixth)]
    _, rows = page_for(db, sixth, came_from=1)   # stepped to from page 1: Back still goes to the item's page
    assert rows[-1] == [prev_(fifth), back(2), next_(items[6])]


# ------------------------------------------------------------------ the taps
def markup(fake):
    return json.loads(fake.messages[101]["reply_markup"])["inline_keyboard"]


def test_stepping_from_the_fifth_to_the_sixth_by_tap_and_back_goes_to_page_two(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    items = post(db, needs=3, info=4)
    bot.layout.ensure()
    tap(bot, f"n:{items[4]['id']}")
    assert n._heading(items[4]) in fake.messages[101]["text"]
    step = next(b for b in markup(fake)[-1] if b["text"] == "▶")
    tap(bot, step["callback_data"])
    assert n._heading(items[5]) in fake.messages[101]["text"] and n._heading(items[4]) not in fake.messages[101]["text"]
    assert markup(fake)[-1][1] == back(2)
    assert n.view(db)["from"] == 2
    tap(bot, f"n:{items[5]['id']}:x")             # Dismiss after the step returns to the item's page
    assert n.view(db) == {**n.view(db), "page": 2, "item": None}
    assert "Page 2 of 2" in fake.messages[101]["text"]


def test_a_neighbour_that_closed_before_the_tap_gets_the_closed_item_page(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    a, b, c = post(db, needs=2, info=1)
    bot.layout.ensure()
    tap(bot, f"n:{b['id']}")
    step = next(x for x in markup(fake)[-1] if x["text"] == "▶")
    assert step["callback_data"] == f"n:{c['id']}"
    n.close(db, c["id"], n.DISMISSED)
    tap(bot, step["callback_data"])                # stale: the shown page still offered the closed neighbour
    text = fake.messages[101]["text"]
    assert n._heading(c) in text and n.GONE_WORDS[n.DISMISSED] in text   # QF-200: its own words, not "dealt with"
    assert n._heading(b) not in text and n._heading(a) not in text
    assert markup(fake) == [[back(1)]]             # the closed page offers Back only: no arrows, no actions


def test_a_neighbour_that_is_gone_says_so_and_shows_the_list(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    a, b = post(db, needs=2)
    bot.layout.ensure()
    tap(bot, f"n:{a['id']}")
    step = next(x for x in markup(fake)[-1] if x["text"] == "▶")
    with db._conn() as conn:
        conn.execute("DELETE FROM notifications WHERE id = ?", (b["id"],))
    tap(bot, step["callback_data"])
    answers = [d["text"] for m, d in fake.calls if m == "answerCallbackQuery"]
    assert answers[-1] == "That item has gone."
    assert n.view(db)["item"] is None and n._heading(a) in fake.messages[101]["text"]


# -------------------------- review S3-1: the list changed while the page was open
def test_dismiss_returns_to_the_page_that_holds_the_item_when_it_closes(db, monkeypatch):
    """Opened on page 1 as item 5; a new Needs you item arrives (it is now item 6, on page 2); Dismiss lands on page 2,
    not on the page stored when it was opened."""
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    items = post(db, needs=3, info=4)
    bot.layout.ensure()
    fifth = items[4]
    tap(bot, f"n:{fifth['id']}")
    assert n.view(db)["from"] == 1
    n.post(db, n.NEEDS, "new", "A new one", "Something else to act on.", emoji="❌", now=T0 + 500)
    bot.layout.redraw()   # the renderer draws the open page with the new item counted (as its tick does), so the
    #                       new-Needs-you jump to page 1 is not what decides the page here
    assert n.page_of(n.open_items(db), fifth["id"], NOW) == 2
    tap(bot, f"n:{fifth['id']}:x")
    assert n.get(db, fifth["id"])["state"] == n.DISMISSED
    assert n.view(db)["page"] == 2 and n.view(db)["item"] is None
    assert "Page 2 of 2" in fake.messages[101]["text"]


def test_a_done_action_returns_to_the_page_that_holds_the_item_when_it_closes(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    items = post(db, needs=3, info=4)
    bot.layout.ensure()
    third = items[2]                                # the oldest Needs you: page 1, item 3
    tap(bot, f"n:{third['id']}")
    for k in range(3):                              # three newer Needs you push it to item 6, page 2
        n.post(db, n.NEEDS, f"new{k}", f"New {k}", "Something else.", emoji="❌", now=T0 + 500 + k)
    bot.layout.redraw()   # the renderer draws the open page with the new item counted (as its tick does), so the
    #                       new-Needs-you jump to page 1 is not what decides the page here
    monkeypatch.setattr(bot, "_dispatch_in_dashboard", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_item_action_done", lambda kind, target: True)
    tap(bot, f"n:{third['id']}:{n.action_ref(third['actions'][0])}", lambda *a: "")
    assert n.get(db, third["id"])["state"] == n.HANDLED
    assert n.view(db)["page"] == 2 and n.view(db)["item"] is None
