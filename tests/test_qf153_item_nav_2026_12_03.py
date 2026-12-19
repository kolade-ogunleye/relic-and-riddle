"""QF-153 (operator-approved, 2026-12-03): the notifications panel's item page, as the phone layout keeps it
(ruling 2026-12-19: Needs you opens in the panel's default view, with its own "k of N" count; an info item opens its
own page from the info list).

A. No position line ("Info · N of M") on an info item's page: it read as a second count, and nothing on the page acted
   on it. The page is the item's heading, a blank line, then its body.
B. ◀ / ▶ in the "← Info" row: the info list's order (newest first), only the arrows that lead somewhere, no ⏮/⏭.
   A step is the list's own "n:<item>" tap, so a neighbour that closed before the tap gets the closed-item page.

Nothing here calls Telegram."""
import json
import re

import pytest

from tests.test_ui01a_notifications_panel import make_bot, notes, tap

T0 = 1_000_000.0
NOW = T0 + 600
BACK = "← Info"


def post(db, needs=0, info=0, t0=T0):
    n = notes()
    for k in range(needs):
        n.post(db, n.NEEDS, f"n{k}", f"Needs {k}", "Something to act on.", emoji="❌",
               actions=[{"text": "Try again", "callback_data": f"retry:r{k}"}], now=t0 + k)
    for k in range(info):
        n.post(db, n.INFO, f"i{k}", f"Info {k}", "A line of info.", emoji="📮", now=t0 + 100 + k)
    return [i for i in n.open_items(db) if i["section"] == n.INFO]


def page_for(db, item):
    n = notes()
    n.set_view(db, 1, item["id"], tapped=NOW)
    return n.render(db, now=NOW)


def back(page=1):
    return {"text": BACK, "callback_data": f"np:i{page}"}


def prev_(item):
    return {"text": "◀", "callback_data": f"n:{item['id']}"}


def next_(item):
    return {"text": "▶", "callback_data": f"n:{item['id']}"}


# ------------------------------------------------------------------ A: no position line
@pytest.mark.parametrize("needs, info, index", [(2, 1, 0), (2, 3, 1), (0, 3, 2), (1, 1, 0)])
def test_an_info_item_page_has_no_position_line(db, needs, info, index):
    n = notes()
    item = post(db, needs, info)[index]
    text, _ = page_for(db, item)
    assert text.split("\n\n", 1)[0] == n._heading(item, None, n.NOTE_LIMIT)   # the heading, then a blank line
    assert not re.search(r"\b\d+ of \d+\b", text)
    assert "Info ·" not in text and "Needs you ·" not in text


# ------------------------------------------------------------------ B: the navigation row
def test_one_info_item_has_only_back(db):
    item = post(db, info=1)[0]
    _, rows = page_for(db, item)
    assert rows[-1] == [back()]
    assert [b["text"] for b in rows[0]] == ["Dismiss"]                # info: no Later


def test_first_middle_and_last_of_three(db):
    a, b, c = post(db, needs=2, info=3)
    assert page_for(db, a)[1][-1] == [back(), next_(b)]
    assert page_for(db, b)[1][-1] == [prev_(a), back(), next_(c)]
    assert page_for(db, c)[1][-1] == [prev_(b), back()]


def test_the_arrows_follow_the_info_list_newest_first(db):
    n = notes()
    items = post(db, needs=2, info=3)
    assert [i["title"] for i in items] == ["Info 2", "Info 1", "Info 0"]
    walked, item = [], items[0]
    while True:
        walked.append(item["id"])
        step = [x for x in page_for(db, item)[1][-1] if x["text"] == "▶"]
        if not step:
            break
        item = n.get(db, int(step[0]["callback_data"].split(":")[1]))
    assert walked == [i["id"] for i in items]


def test_no_arrow_in_an_action_row_and_no_skip_arrows(db):
    for item in post(db, needs=3, info=4):
        _, rows = page_for(db, item)
        for row in rows[:-1]:
            assert not any(b["text"] in {"◀", "▶", "⏮", "⏭"} or b["callback_data"].startswith("np:") for b in row)
        assert not any(b["text"] in {"⏮", "⏭"} for b in rows[-1])
        for row in rows:
            for b in row:
                assert len(b["callback_data"].encode()) <= 64 and len(b["text"]) <= 28


def test_back_opens_the_info_list_page_that_holds_the_item(db):
    n = notes()
    items = post(db, info=n.INFO_ROOM + 2)
    assert page_for(db, items[0])[1][-1][0] == back(1)
    assert page_for(db, items[-1])[1][-1][1] == back(2)


# ------------------------------------------------------------------ the taps
def markup(fake):
    return json.loads(fake.messages[101]["reply_markup"])["inline_keyboard"]


def test_a_neighbour_that_closed_before_the_tap_gets_the_closed_item_page(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    a, b, c = post(db, info=3)
    bot.layout.ensure()
    tap(bot, f"n:{b['id']}")
    step = next(x for x in markup(fake)[-1] if x["text"] == "▶")
    assert step["callback_data"] == f"n:{c['id']}"
    n.close(db, c["id"], n.DISMISSED)
    tap(bot, step["callback_data"])                # stale: the shown page still offered the closed neighbour
    text = fake.messages[101]["text"]
    assert n._heading(c) in text and n.GONE_WORDS[n.DISMISSED] in text   # QF-200: its own words, not "dealt with"
    assert n._heading(b) not in text and n._heading(a) not in text
    assert markup(fake) == [[{"text": "← Back", "callback_data": "np:i1"}]]   # Back only: no arrows, no actions


def test_a_neighbour_that_is_gone_says_so_and_shows_the_default_view(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    a, b = post(db, info=2)
    bot.layout.ensure()
    tap(bot, f"n:{a['id']}")
    step = next(x for x in markup(fake)[-1] if x["text"] == "▶")
    with db._conn() as conn:
        conn.execute("DELETE FROM notifications WHERE id = ?", (b["id"],))
    tap(bot, step["callback_data"])
    answers = [d["text"] for m, d in fake.calls if m == "answerCallbackQuery"]
    assert answers[-1] == "That item has gone."
    assert n.is_home(n.view(db)) and "ℹ️ 1 info" in fake.messages[101]["text"]


def test_dismissing_an_info_item_opens_the_next_one(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    n = notes()
    a, b, c = post(db, info=3)
    bot.layout.ensure()
    tap(bot, f"n:{b['id']}")
    tap(bot, f"n:{b['id']}:x")
    assert n.get(db, b["id"])["state"] == n.DISMISSED
    text = fake.messages[101]["text"]
    assert text.startswith(n._heading(c, None, n.NOTE_LIMIT)) and "Dismissed Info 1 · Undo" in n.plain(text)
    tap(bot, f"n:{c['id']}:x")                     # the last one: the one before it
    assert fake.messages[101]["text"].startswith(n._heading(a, None, n.NOTE_LIMIT))
