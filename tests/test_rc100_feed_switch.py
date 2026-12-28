"""rc100: Facebook text posts and photo cards are switched on and off in the bot (src/feed_switch.py), on The week. The
stored choice wins over FB_TEXT_POSTS / FB_PHOTO_CARDS, which stay the starting values; it is read at each use."""
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src import config, control, fb_photo_card, fb_text_post as ft, feed_switch, posting_view, telegram_ui
from src.telegram_commands import normalise_command

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)   # a Wednesday


@pytest.fixture
def desk(db, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", False)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "fri:F2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", ["sat", "sun"])
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue", "wed", "thu"])
    db.handle = control.make_command_handler(db, lambda: None, lambda *a: "")
    return db


def _codes(rows):
    return [b["callback_data"] for row in rows for b in row]


def _audit(db):
    return [r["payload"] for r in db.list_audit_logs(50) if r["action"] == "setting"]


def test_nothing_changes_at_install_and_then_the_stored_choice_wins(desk, monkeypatch):
    assert not feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    assert feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")   # the starting value, nothing chosen
    desk.handle("v2.feedoff", "text")
    assert not feed_switch.on(desk, "text")                    # chosen: it wins over the setting
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    desk.handle("v2.feedon", "text")
    assert feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")
    desk.set_setting(feed_switch.STATE, "not json")
    assert not feed_switch.on(desk, "text")                    # unreadable: the starting value


def test_the_week_shows_both_switches_and_turning_on_asks_once_more(desk):
    text, rows = desk.handle("cslots", "")
    labels = [b["text"] for row in rows for b in row]
    assert "📝 Text posts: off" in labels and "🏞 Photo cards: off" in labels
    text, rows = desk.handle("v2.feed", "text")
    assert "Text posts: off" in text and "Mon “The Detail”, Fri “Myth vs evidence”" in text and "09:00" in text
    assert "v2.feedask:text" in _codes(rows) and "v2.feed:photo" in _codes(rows)
    text, rows = desk.handle("v2.feedask", "text")
    assert "Turn text posts on?" in text and "Nothing posts by itself" in text
    assert not feed_switch.on(desk, "text") and not _audit(desk)      # asking changes nothing
    text, rows = desk.handle("v2.feedon", "text")
    assert "Turned on" in text and "v2.feedoff:text" in _codes(rows) and feed_switch.on(desk, "text")
    assert "📝 Text posts: on" in [b["text"] for row in desk.handle("cslots", "")[1] for b in row]
    assert "📝 Text post 09:00" in posting_view.slots_screen(desk, now=NOW)[0]   # its slots are on The week at once
    desk.handle("v2.feedon", "text")
    assert "Already on" in desk.handle("v2.feedask", "text")[0]
    desk.handle("v2.feedoff", "text")
    assert "Already off" in desk.handle("v2.feedoff", "text")[0]
    assert _audit(desk) == ["Facebook text posts: off", "Facebook text posts: on"]   # each change once


def test_turning_off_says_what_becomes_of_the_approved_posts_and_drafts(desk):
    desk.handle("v2.feedon", "text")
    desk.create_run("r1", desk.list_all_topics()[0]["id"])
    desk.add_scheduled_post("r1", "fb_text", "2026-12-11T14:00:00+00:00", [])
    desk.add_scheduled_post("r1", "fb_photo", "2026-12-12T17:00:00+00:00", [])
    desk.add_scheduled_post("r1", "fb_text", "2026-12-14T14:00:00+00:00", [], status=ft.DRAFT)
    text, _ = desk.handle("v2.feedoff", "text")
    assert "1 approved text post stays booked and will post" in text and "11 Dec" in text
    assert "⏹ Cancel text post" in text and "1 draft waits for your review" in text
    assert len(desk.list_scheduled_posts(("pending",))) == 2    # nothing was cancelled
    assert "1 approved photo card stays booked" in desk.handle("v2.feedoff", "photo")[0]


def test_a_kind_without_a_free_day_is_not_switched_on_and_says_why(desk, monkeypatch):
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", None)   # carousels go to Facebook on all seven days
    for command in ("v2.feedask", "v2.feedon"):
        for kind in feed_switch.KINDS:
            text, rows = desk.handle(command, kind)
            assert "Not turned on" in text and "the carousel goes to Facebook then" in text, (command, kind)
            assert "FACEBOOK_CAROUSEL_DAYS" in text and not feed_switch.on(desk, kind)
            assert f"v2.feedon:{kind}" not in _codes(rows)
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue"])
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["sat:F1", "sun:F1"])
    desk.handle("v2.feedon", "text")
    assert "a text post goes out then" in desk.handle("v2.feedon", "photo")[0] and not feed_switch.on(desk, "photo")
    desk.handle("v2.feedoff", "text")
    desk.handle("v2.feedon", "photo")
    assert feed_switch.on(desk, "photo") and fb_photo_card.slot_days(desk) == ["sat", "sun"]
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "9 o'clock")
    assert "cannot be read" in desk.handle("v2.feedon", "text")[0] and not feed_switch.on(desk, "text")


def test_the_planner_reads_the_switch_at_each_pass(desk, monkeypatch):
    asked = []
    monkeypatch.setattr(ft, "source_run", lambda db, slot: asked.append(slot))
    ft.plan_drafts(desk, NOW)
    fb_photo_card.plan_drafts(desk, NOW)
    assert asked == []
    desk.handle("v2.feedon", "text")
    ft.plan_drafts(desk, NOW)
    assert asked
    desk.handle("v2.feedoff", "text")
    asked.clear()
    ft.plan_drafts(desk, NOW)
    assert asked == []


def test_every_screen_has_a_way_back_and_labels_that_show_whole(desk):
    for code in ("v2.feed", "v2.feedask", "v2.feedon", "v2.feedoff"):
        assert telegram_ui.SCREENS[code][2] == "cslots:" and code in telegram_ui.BUTTONS
        assert telegram_ui.replayable(f"{code}:text") == (code == "v2.feed")
        for kind in ("", *feed_switch.KINDS):
            text, rows = desk.handle(code, kind)
            assert telegram_ui.long_labels(rows) == [] and "<code>" not in text and "None" not in text.split("\n")
    assert "v2.feedon" in telegram_ui.STARTS
    assert normalise_command("posts", "facebook") == ("v2.feed", "")


def test_only_the_switch_reads_the_two_settings():
    """A new direct read would ignore what was chosen in the bot."""
    direct = re.compile(r"FB_TEXT_POSTS\b|FB_PHOTO_CARDS\b")
    found = {}
    for path in [ROOT / "main.py", *(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if direct.search(line.partition("#")[0]) and re.search("config|getenv|environ", line)]
        if lines:
            found[path.name] = len(lines)
    assert found == {"config.py": 2, "feed_switch.py": 1}
    loose = [f"{p.name}: {m.group(0)}" for p in (ROOT / "src").glob("*.py")   # the slots of a kind know the switch
             for m in re.finditer(r"(?:fb_photo_card|pc|photo_card)\.slot_(?:days\(\)|on\(\w+\))",
                                  p.read_text(encoding="utf-8"))]
    assert loose == []
